// Package stagedtaskstore reads staged-task authority from fenced Firestore snapshots.
package stagedtaskstore

import (
	"context"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
	return s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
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
			if found && readErr == nil {
				row = candidateDocument(data, generation)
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
		if budget == 0 {
			return scanLimit()
		}
		scan.Limit = min(500, budget, min(500, offset)+remaining)
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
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
	return nil
}

func scanAll(tx docstore.TenantReadTx, scan docstore.GroupScan, budget int, visit func(docstore.ScanRow)) error {
	for ; budget > 0; budget -= scan.Limit {
		scan.Limit = min(500, budget)
		page, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		for _, row := range page {
			visit(row)
		}
		if len(page) < scan.Limit {
			return nil
		}
		scan, err = scan.AfterRow(page[len(page)-1])
		if err != nil {
			return err
		}
	}
	return scanLimit()
}

// Projection reads historical and compatibility rows under one generation snapshot.
func (s *Store) Projection(ctx context.Context, call apix.Call) (legacy, candidates []stagedtasks.Document, err error) {
	err = s.read(ctx, call, func(tx docstore.TenantReadTx, generation int64) error {
		scan := docstore.GroupScan{Collection: "staged_tasks", Fields: []string{
			"description", "completed", "created_at", "updated_at", "due_at", "source",
			"priority", "metadata", "category", "relevance_score",
		}}
		if scanErr := scanAll(tx, scan, maxScanRows, func(row docstore.ScanRow) {
			row.Fields["id"] = path.Base(row.Path)
			legacy = append(legacy, row.Fields)
		}); scanErr != nil {
			return scanErr
		}
		return scanAll(tx, candidateScan(generation), maxScanRows, func(row docstore.ScanRow) {
			if data := candidateDocument(row.Fields, generation); data != nil {
				candidates = append(candidates, data)
			}
		})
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
