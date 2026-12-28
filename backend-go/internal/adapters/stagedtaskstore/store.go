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

// legacySources maps each stored historical row to its conversation, or to "" when it names none.
type legacySources map[string]string

func stringField(row map[string]any, name string) string {
	if value, ok := row[name].(string); ok {
		return value
	}
	return ""
}

// conversations lists where a Candidate comes from: the conversations it cites, and those of the
// historical rows it stands for.
func (l legacySources) conversations(row stagedtasks.Document) []string {
	ids := stagedtasks.ConversationEvidence(row)
	for _, id := range stagedtasks.LegacyIDs(row) {
		ids = append(ids, l[id])
	}
	return ids
}

// onScreen reports whether the owner's screen showed the task too. That capture is a source of its own.
func onScreen(row stagedtasks.Document) bool {
	refs, ok := row["evidence_refs"].([]any)
	return ok && slices.ContainsFunc(refs, func(ref any) bool { return object(ref)["kind"] == "local_screen" })
}

// gone reports whether a conversation of the Candidate is deleted and none of its sources is left.
// A historical row whose conversation cannot be checked is still a source.
func (l legacySources) gone(row stagedtasks.Document, deleted docstore.DeletedSet) bool {
	return deleted.All(l.conversations(row)) && !onScreen(row) && !slices.ContainsFunc(stagedtasks.LegacyIDs(row), func(id string) bool {
		conversation, stored := l[id]
		return stored && !deleted[conversation]
	})
}

// sourcesDeleted reads the historical rows that these Candidates stand for and the deletion markers
// of all their conversations. It returns which Candidates are gone.
func sourcesDeleted(tx docstore.TenantReadTx, rows ...stagedtasks.Document) (gone func(stagedtasks.Document) bool, err error) {
	var ids []string
	for _, row := range rows {
		ids = append(ids, stagedtasks.LegacyIDs(row)...)
	}
	slices.Sort(ids)
	ids = slices.DeleteFunc(slices.Compact(ids), func(id string) bool { return !docstore.StorableID(id) })
	if len(ids) > maxScanRows {
		return nil, scanLimit()
	}
	legacy := legacySources{}
	for chunk := range slices.Chunk(ids, 100) {
		found, readErr := tx.GetMany("staged_tasks", chunk)
		if readErr != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, readErr) // The row names the conversation to check.
		}
		for i, row := range found {
			if row.Exists {
				legacy[chunk[i]] = stringField(row.Fields, "conversation_id")
			}
		}
	}
	var conversations []string
	for _, row := range rows {
		conversations = append(conversations, legacy.conversations(row)...)
	}
	deleted, err := tx.DeletedConversations(conversations)
	return func(row stagedtasks.Document) bool { return legacy.gone(row, deleted) }, err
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
	// After More, so that a page with hidden rows does not end the paging.
	gone, err := sourcesDeleted(tx, result.Rows...)
	if err != nil {
		return err
	}
	result.Rows = slices.DeleteFunc(result.Rows, gone)
	return nil
}

func scanAll(tx docstore.TenantReadTx, scan docstore.GroupScan, budget int, visit func(docstore.ScanRow)) error {
	// Compatibility ranks across the whole collection. Other callers impose
	// a row budget and must never receive a partial projection.
	for {
		scan.Limit = 500
		if budget > 0 {
			scan.Limit = min(scan.Limit, budget)
		}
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
		if budget > 0 {
			budget -= len(page)
			if budget == 0 {
				return scanLimit()
			}
		}
		scan, err = scan.AfterRow(page[len(page)-1])
		if err != nil {
			return err
		}
	}
}

// Projection reads historical and compatibility rows under one generation snapshot.
func (s *Store) Projection(ctx context.Context, call apix.Call) (legacy, candidates []stagedtasks.Document, err error) {
	err = s.read(ctx, call, func(tx docstore.TenantReadTx, generation int64) error {
		if e := projectionRows(tx, generation, &legacy, &candidates, maxScanRows); e != nil {
			return e
		}
		return closeDeletedRows(tx, legacy, candidates)
	})
	return legacy, candidates, err
}

// closeDeletedRows closes, in this read only, the open historical rows whose conversation is
// deleted and the open Candidates with no source left.
func closeDeletedRows(tx docstore.TenantReadTx, rows, candidates []stagedtasks.Document) error {
	legacy := legacySources{}
	var open []stagedtasks.Document
	var conversations []string
	for _, row := range rows {
		conversation := stringField(row, "conversation_id")
		legacy[stringField(row, "id")] = conversation
		if row["completed"] != true {
			conversations = append(conversations, conversation)
		}
	}
	for _, row := range candidates {
		if row["status"] == "pending" && stagedtasks.Compatible(row) {
			open = append(open, row)
			conversations = append(conversations, legacy.conversations(row)...)
		}
	}
	deleted, err := tx.DeletedConversations(conversations)
	if err != nil {
		return err
	}
	for _, row := range rows {
		if deleted[stringField(row, "conversation_id")] {
			row["completed"] = true
		}
	}
	for _, row := range open {
		if legacy.gone(row, deleted) {
			row["status"] = "expired"
		}
	}
	return nil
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

// expireDeletedSources closes, in this read only, the open suggestions whose conversations are
// all deleted. The rows stay in the sample, so a mute on one still covers its duplicates.
func expireDeletedSources(tx docstore.TenantReadTx, rows []stagedtasks.Document, now time.Time) error {
	var open []stagedtasks.Document
	for _, row := range rows {
		if stagedtasks.OpenSuggestion(row, now) {
			open = append(open, row)
		}
	}
	gone, err := sourcesDeleted(tx, open...)
	if err != nil {
		return err
	}
	for _, row := range open {
		if gone(row) {
			row["status"] = "expired"
		}
	}
	return nil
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

func projectionRows(tx docstore.TenantReadTx, generation int64, legacy, candidates *[]stagedtasks.Document, budget int) error {
	scan := docstore.GroupScan{Collection: "staged_tasks", Fields: []string{
		"description", "completed", "created_at", "updated_at", "due_at", "source",
		"priority", "metadata", "category", "relevance_score", "conversation_id",
	}}
	if scanErr := scanAll(tx, scan, budget, func(row docstore.ScanRow) {
		row.Fields["id"] = path.Base(row.Path)
		*legacy = append(*legacy, row.Fields)
	}); scanErr != nil {
		return scanErr
	}
	if scanErr := scanAll(tx, candidateScan(generation), budget, func(row docstore.ScanRow) {
		if data := candidateDocument(row.Fields, generation); data != nil {
			*candidates = append(*candidates, data)
		}
	}); scanErr != nil {
		return scanErr
	}
	return nil
}
