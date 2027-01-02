// Package stagedtaskstore reads staged-task authority from fenced Firestore snapshots.
package stagedtaskstore

import (
	"context"
	"errors"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Bound physical rows per collection. A partial projection would give the
// wrong ordering or expose a suppressed candidate, so fail the whole page.
const maxScanRows = 5000

func scanLimit() error {
	return &apix.Error{Status: 503, Reason: "task_scan_limit", Detail: "Task projection unavailable"}
}

// Store implements the staged-task reader.
type Store struct{ docs *docstore.Store }

// New constructs the reader without performing I/O.
func New(docs *docstore.Store) *Store { return &Store{docs: docs} }

func (s *Store) read(ctx context.Context, call apix.Call, fn func(docstore.TenantReadTx, int64) error) error {
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var data map[string]any
		if _, err := tx.Get([]string{controlCollection, "state"}, &data); err != nil {
			return err
		}
		// Python returns the default control for malformed legacy records.
		control, err := parseWorkflowControl(data)
		if err != nil {
			return fn(tx, 0)
		}
		return fn(tx, control.generation)
	})
	if errors.Is(err, docstore.ErrDeletionsUnread) {
		return &apix.Error{Status: 503, Reason: "deletion_check_failed", Detail: "Service temporarily unavailable. Try again shortly.",
			Header: map[string]string{"Retry-After": "2"}}
	}
	return err
}

// Control reads the current account generation.
func (s *Store) Control(ctx context.Context, call apix.Call) (generation int64, err error) {
	err = s.read(ctx, call, func(_ docstore.TenantReadTx, value int64) error {
		generation = value
		return nil
	})
	return generation, err
}

// Candidate returns the current-generation row, or nil when it is absent.
func (s *Store) Candidate(ctx context.Context, call apix.Call, id string) (row stagedtasks.Document, err error) {
	_, pathErr := docstore.Doc("users", call.Tenant(), "candidates", id)
	if pathErr == nil {
		err = s.read(ctx, call, func(tx docstore.TenantReadTx, generation int64) error {
			var data map[string]any
			found, readErr := tx.Get([]string{"candidates", id}, &data)
			if readErr != nil || !found {
				return readErr
			}
			candidate := candidateDocument(data, generation)
			gone, readErr := sourcesDeleted(tx, candidate)
			if readErr == nil && !gone(candidate) {
				row = candidate
			}
			return readErr
		})
	}
	return row, err
}

func candidateScan(generation int64) docstore.GroupScan {
	return docstore.GroupScan{
		Collection: "candidates", FullDocument: true,
		Filters: []docstore.Filter{{Field: "account_generation", Operator: "==", Value: generation}},
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
	}
}

// Candidates reads a page and counts one extra valid result within the raw lookahead.
func (s *Store) Candidates(ctx context.Context, call apix.Call, status string, limit, offset int) (result stagedtasks.Page, err error) {
	result.Rows = []stagedtasks.Document{}
	err = s.read(ctx, call, func(tx docstore.TenantReadTx, generation int64) error {
		scan := candidateScan(generation)
		if status != "" {
			scan.Filters = append(scan.Filters, docstore.Filter{Field: "status", Operator: "==", Value: status})
		}
		return candidatePage(tx, scan, generation, limit, offset, &result)
	})
	return result, err
}

func candidatePage(tx docstore.TenantReadTx, scan docstore.GroupScan, generation int64, limit, offset int, result *stagedtasks.Page) error {
	remaining := limit + 1
	scan.Offset = min(offset, 500)
	offset -= scan.Offset
	budget := maxScanRows - scan.Offset
	for remaining > 0 {
		// One row past the budget tells a longer collection from one that ends here.
		scan.Limit = min(500, budget+1, min(500, offset)+remaining)
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		if len(page) > budget {
			return scanLimit()
		}
		budget -= len(page)
		start := min(offset, len(page))
		offset -= start
		remaining -= len(page) - start
		for _, row := range page[start:] {
			if data := candidateDocument(row.Fields, generation); data != nil {
				result.Rows = append(result.Rows, data)
			}
		}
		if len(page) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(page[len(page)-1])
		if err != nil {
			return err
		}
	}
	result.More = len(result.Rows) > limit
	result.Rows = result.Rows[:min(limit, len(result.Rows))]
	// After More, so that a page with hidden rows does not end the paging.
	gone, err := sourcesDeleted(tx, result.Rows...)
	if err != nil {
		return err
	}
	result.Rows = slices.DeleteFunc(result.Rows, gone)
	return nil
}

// scanAll visits every row, a page at a time. A positive budget is the most rows a caller accepts:
// one more row refuses the read, because a partial projection must never be returned.
func scanAll(tx docstore.TenantReadTx, scan docstore.GroupScan, budget int, visit func(docstore.ScanRow)) error {
	bounded := budget > 0
	for {
		scan.Limit = 500
		if bounded {
			// The extra row tells a collection that fills the budget from one that exceeds it.
			scan.Limit = min(scan.Limit, budget+1)
		}
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		rows := page
		if bounded {
			rows = page[:min(budget, len(page))]
			budget -= len(rows)
		}
		for _, row := range rows {
			visit(row)
		}
		if len(rows) < len(page) {
			return scanLimit()
		}
		if len(page) < scan.Limit {
			return nil
		}
		scan, err = scan.AfterRow(page[len(page)-1])
		if err != nil {
			return err
		}
	}
}

// Projection reads historical and compatibility rows under one generation snapshot. The route has
// no rate limit, so each collection stops at maxScanRows. Python has no such limit. A longer
// collection answers 503, because a partial one could rank wrongly or show a superseded row.
func (s *Store) Projection(ctx context.Context, call apix.Call) (legacy, candidates []stagedtasks.Document, err error) {
	err = s.read(ctx, call, func(tx docstore.TenantReadTx, generation int64) error {
		if e := projectionRows(tx, generation, &legacy, &candidates, maxScanRows); e != nil {
			return e
		}
		return closeDeletedRows(tx, legacy, candidates)
	})
	return legacy, candidates, err
}

// Inventory returns only the ordered historical IDs needed by the dry-run report.
func (s *Store) Inventory(ctx context.Context, call apix.Call, after string, limit int) (generation int64, ids []string, err error) {
	scan := docstore.GroupScan{Collection: "staged_tasks", Fields: []string{"completed"}, Limit: limit}
	if after != "" {
		uid := call.Tenant()
		if _, pathErr := docstore.Doc("users", uid, "staged_tasks", after); pathErr != nil {
			return 0, nil, pathErr
		}
		scan.AfterPath = "users/" + uid + "/staged_tasks/" + after
	}
	err = s.read(ctx, call, func(tx docstore.TenantReadTx, current int64) error {
		generation = current
		page, scanErr := tx.ScanChildren(nil, scan)
		for _, row := range page {
			ids = append(ids, path.Base(row.Path))
		}
		return scanErr
	})
	return generation, ids, err
}

// Suggested reads the bounded Candidate sample and active attention overrides.
func (s *Store) Suggested(ctx context.Context, call apix.Call, now time.Time) ([]stagedtasks.Document, map[string]bool, error) {
	rows := make([]stagedtasks.Document, 0)
	keys := make(map[string]bool)
	err := s.read(ctx, call, func(tx docstore.TenantReadTx, generation int64) error {
		scan := candidateScan(generation)
		scan.Limit = 500
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		for _, raw := range page {
			if row := candidateDocument(raw.Fields, generation); row != nil {
				rows = append(rows, row)
			}
		}
		if len(rows) == 0 {
			return nil
		}
		if err := expireDeletedSources(tx, rows, now); err != nil {
			return err
		}
		return scanAll(tx, overrideScan(generation, now), maxScanRows, func(row docstore.ScanRow) {
			if key, ok := row.Fields["dedupe_key"].(string); ok && key != "" {
				keys[key] = true
			}
		})
	})
	return rows, keys, err
}

func overrideScan(generation int64, now time.Time) docstore.GroupScan {
	return docstore.GroupScan{
		Collection: "task_attention_overrides", Fields: []string{"dedupe_key", "expires_at"},
		Filters: []docstore.Filter{
			{Field: "account_generation", Operator: "==", Value: generation},
			{Field: "expires_at", Operator: ">", Value: now},
		},
		Orders: []docstore.ScanOrder{{Field: "expires_at"}},
	}
}

// projectionRows reads both collections, each up to budget rows, or to its end when budget is 0.
// Neither query can leave closed rows out. Old staged rows have no completed field, which an
// equality filter would drop, and a closed Candidate still suppresses the rows it stands for.
func projectionRows(tx docstore.TenantReadTx, generation int64, legacy, candidates *[]stagedtasks.Document, budget int) error {
	scan := docstore.GroupScan{Collection: "staged_tasks", Fields: []string{
		"description", "completed", "created_at", "updated_at", "due_at", "source",
		"priority", "metadata", "category", "relevance_score", "conversation_id",
		"is_locked", "source_conversation_id", "provenance", "evidence_refs",
	}}
	if scanErr := scanAll(tx, scan, budget, func(row docstore.ScanRow) {
		id := path.Base(row.Path)
		if pyvalue.Truthy(row.Fields["completed"]) {
			// A closed row only names the conversation of a Candidate that stands for it.
			row.Fields = map[string]any{"completed": true, "conversation_id": row.Fields["conversation_id"]}
		}
		row.Fields["id"] = id
		*legacy = append(*legacy, row.Fields)
	}); scanErr != nil {
		return scanErr
	}
	if scanErr := scanAll(tx, candidateScan(generation), budget, func(row docstore.ScanRow) {
		if data := candidateDocument(row.Fields, generation); stagedtasks.Compatible(data) {
			*candidates = append(*candidates, data)
		}
	}); scanErr != nil {
		return scanErr
	}
	return nil
}
