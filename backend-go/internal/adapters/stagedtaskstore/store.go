// Package stagedtaskstore reads staged-task authority from fenced Firestore snapshots.
package stagedtaskstore

import (
	"context"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store implements the staged-task reader.
type Store struct{ docs *docstore.Store }

// New constructs the reader without performing I/O.
func New(docs *docstore.Store) *Store { return &Store{docs: docs} }

func (s *Store) read(ctx context.Context, call apix.Call, fn func(*docstore.Tx, docstore.Ref, int64) error) error {
	uid := call.Tenant()
	parent, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	control, err := docstore.Doc("users", uid, "task_intelligence_control", "state")
	if err != nil {
		return err
	}
	return s.docs.FencedRead(ctx, call, uid, func(tx *docstore.Tx) error {
		var data map[string]any
		if _, err := tx.Get(control, &data); err != nil {
			return err
		}
		generation, ok := data["account_generation"].(int64)
		if !ok {
			generation = 0
		}
		return fn(tx, parent, max(0, generation))
	})
}

// Control reads the current account generation.
func (s *Store) Control(ctx context.Context, call apix.Call) (generation int64, err error) {
	err = s.read(ctx, call, func(_ *docstore.Tx, _ docstore.Ref, value int64) error {
		generation = value
		return nil
	})
	return generation, err
}

func candidateFields() []string {
	return []string{
		"subject_kind", "proposed_action", "task_id", "task_change", "workstream_proposal",
		"capture_confidence", "ownership_confidence", "goal_id", "workstream_id", "evidence_refs",
		"source_surface", "compatibility", "reminder_origin", "creation_receipt", "candidate_id",
		"status", "account_generation", "idempotency_key", "resolution_reason", "result_task_id",
		"result_workstream_id", "created_at", "resolved_at", "expires_at",
	}
}

func candidateDocument(row map[string]any, generation int64) stagedtasks.Document {
	id, hasID := row["candidate_id"].(string)
	created, hasCreated := row["created_at"].(time.Time)
	if !hasID || !hasCreated || id == "" || row["account_generation"] != generation || created.IsZero() {
		return nil
	}
	status, hasStatus := row["status"].(string)
	if !hasStatus || status == "" {
		row["status"] = "pending"
	} else if !slices.Contains([]string{"pending", "accepted", "rejected", "expired"}, status) {
		return nil
	}
	document := make(stagedtasks.Document)
	for _, field := range candidateFields() {
		document[field] = row[field]
	}
	return document
}

// Candidate returns the current-generation row, or nil when it is absent.
func (s *Store) Candidate(ctx context.Context, call apix.Call, id string) (row stagedtasks.Document, err error) {
	ref, pathErr := docstore.Doc("users", call.Tenant(), "candidates", id)
	if pathErr == nil {
		err = s.read(ctx, call, func(tx *docstore.Tx, _ docstore.Ref, generation int64) error {
			var data map[string]any
			found, readErr := tx.Get(ref, &data)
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
		Collection: "candidates", Fields: candidateFields(),
		Filters: []docstore.Filter{{Field: "account_generation", Operator: "==", Value: generation}},
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
	}
}

func advance(scan *docstore.GroupScan, last docstore.ScanRow) {
	scan.AfterPath = last.Path
	scan.After = nil
	for _, order := range scan.Orders {
		scan.After = append(scan.After, last.Fields[order.Field])
	}
}

// Candidates reads a page and counts one extra valid result within the raw lookahead.
func (s *Store) Candidates(ctx context.Context, call apix.Call, status string, limit, offset int) (result stagedtasks.Page, err error) {
	result.Rows = []stagedtasks.Document{}
	err = s.read(ctx, call, func(tx *docstore.Tx, parent docstore.Ref, generation int64) error {
		scan := candidateScan(generation)
		if status != "" {
			scan.Filters = append(scan.Filters, docstore.Filter{Field: "status", Operator: "==", Value: status})
		}
		return candidatePage(tx, parent, scan, generation, limit, offset, &result)
	})
	return result, err
}

func candidatePage(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, generation int64, limit, offset int, result *stagedtasks.Page) error {
	remaining := limit + 1
	for remaining > 0 {
		scan.Limit = min(500, remaining)
		if offset >= 500 {
			scan.Limit = 500
		} else if offset > 0 {
			scan.Limit = min(500, offset+remaining)
		}
		page, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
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
		advance(&scan, page[len(page)-1])
	}
	result.More = len(result.Rows) > limit
	result.Rows = result.Rows[:min(limit, len(result.Rows))]
	return nil
}

func scanAll(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, visit func(docstore.ScanRow)) error {
	scan.Limit = 500
	for {
		page, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
		for _, row := range page {
			visit(row)
		}
		if len(page) < scan.Limit {
			return nil
		}
		advance(&scan, page[len(page)-1])
	}
}

// Projection reads historical and compatibility rows under one generation snapshot.
func (s *Store) Projection(ctx context.Context, call apix.Call) (legacy, candidates []stagedtasks.Document, err error) {
	err = s.read(ctx, call, func(tx *docstore.Tx, parent docstore.Ref, generation int64) error {
		scan := docstore.GroupScan{Collection: "staged_tasks", Fields: []string{
			"description", "completed", "created_at", "updated_at", "due_at", "source",
			"priority", "metadata", "category", "relevance_score",
		}}
		if scanErr := scanAll(tx, parent, scan, func(row docstore.ScanRow) {
			row.Fields["id"] = path.Base(row.Path)
			legacy = append(legacy, row.Fields)
		}); scanErr != nil {
			return scanErr
		}
		return scanAll(tx, parent, candidateScan(generation), func(row docstore.ScanRow) {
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
	err = s.read(ctx, call, func(tx *docstore.Tx, parent docstore.Ref, current int64) error {
		generation = current
		page, scanErr := tx.ScanChildren(parent, scan)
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
	err := s.read(ctx, call, func(tx *docstore.Tx, parent docstore.Ref, generation int64) error {
		scan := candidateScan(generation)
		scan.Limit = 500
		page, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
		for _, raw := range page {
			if row := candidateDocument(raw.Fields, generation); row != nil {
				rows = append(rows, row)
			}
		}
		return scanAll(tx, parent, overrideScan(generation, now), func(row docstore.ScanRow) {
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
