package memorystore

import (
	"cmp"
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"iter"
	"maps"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	queueCollection = "memory_review_queue"
	cursorSchema    = "memory_review_legacy_scan_cursor.v1"
	reviewPage      = 100
	repairBatch     = 200
	// Share the existing deletion lookup ceiling across all ranked and legacy pages.
	reviewMarkerBudget = 5000
)

// Queue reads the owner’s ranked and legacy review pages and repairs stale projections.
type Queue struct {
	*Store
	Clock clock.Clock
}

type repair struct {
	id      string
	version time.Time
	changes fields
}

type reviewWalk struct {
	memories.ReviewQuery
	owner, cursor   string
	now             time.Time
	rows            []map[string]any
	seen            map[string]bool
	repairs         []repair
	markerReadsLeft int
	clear           bool
	next            string
}

// ListReviews fences writes and conditions each repair on the version that was projected.
func (q Queue) ListReviews(ctx context.Context, call apix.Call, query memories.ReviewQuery) ([]map[string]any, error) {
	rows, err := q.listReviews(ctx, call, query)
	if err != nil && !errors.Is(err, docstore.ErrOwnerDeleting) && !errors.Is(err, context.Canceled) {
		return nil, &apix.Error{Status: 503, Reason: memories.ReviewUnavailable, Header: map[string]string{"Retry-After": "2"},
			Detail: map[string]string{"code": "conversation_processing_retryable", "message": "Conversation processing is temporarily unavailable. Please retry."}}
	}
	return rows, err
}

func (q Queue) listReviews(ctx context.Context, call apix.Call, query memories.ReviewQuery) ([]map[string]any, error) {
	digest := sha256.Sum256([]byte(query.Status))
	owner := call.Tenant()
	var w reviewWalk
	err := q.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		w = reviewWalk{
			ReviewQuery: query, markerReadsLeft: reviewMarkerBudget, owner: owner, cursor: fmt.Sprintf("review_queue_legacy_scan_%x", digest[:8]),
			now: q.Clock.Now().UTC(), seen: map[string]bool{}, rows: []map[string]any{},
		}
		if err := w.ranked(tx); err != nil {
			return err
		}
		return w.legacy(tx)
	})
	if err != nil {
		return nil, err
	}
	for batch := range reviewBatches(w) {
		if err = q.docs.Fenced(ctx, call, w.owner, batch.commit); err != nil {
			return nil, err
		}
	}
	slices.SortStableFunc(w.rows, compareReviews)
	rows := w.rows[:min(w.Limit, len(w.rows))]
	for _, row := range rows {
		if _, err = reviewValue(row); err != nil {
			return nil, err
		}
	}
	return rows, nil
}

func compareReviews(a, b map[string]any) int {
	x, _ := number(a["impact"])
	y, _ := number(b["impact"])
	at, _ := date(a["created_at"])
	bt, _ := date(b["created_at"])
	return cmp.Or(cmp.Compare(y, x), bt.Compare(at), cmp.Compare(reviewID(b["review_id"]), reviewID(a["review_id"])))
}

func (w *reviewWalk) scan() docstore.GroupScan {
	s := docstore.GroupScan{Collection: queueCollection, FullDocument: true, DocumentIDDescending: true, Limit: reviewPage}
	if w.Status != "" {
		s.Filters = []docstore.Filter{{Field: "status", Operator: "==", Value: w.Status}}
	}
	return s
}

func (w *reviewWalk) ranked(tx docstore.TenantReadTx) error {
	s := w.scan()
	s.Limit = min(s.Limit, w.Limit)
	s.Orders = []docstore.ScanOrder{{Field: "impact", Descending: true}, {Field: "created_at", Descending: true}}
	// Allow two extra pages for rows whose canonical source has gone stale.
	for range (w.Limit+s.Limit-1)/s.Limit + 2 {
		rows, err := tx.ScanChildren(nil, s)
		if err != nil {
			return err
		}
		if err = w.project(tx, rows, false); err != nil {
			return err
		}
		if len(rows) < s.Limit || len(w.rows) >= w.Limit {
			return nil
		}
		s, err = s.AfterRow(rows[len(rows)-1])
		if err != nil {
			return err
		}
	}
	return nil
}

func (w *reviewWalk) legacy(tx docstore.TenantReadTx) error {
	s := w.scan()
	var state fields
	found, err := tx.Get([]string{"memory_state", w.cursor}, &state)
	if err != nil {
		return err
	}
	w.clear = found
	if id := state.text("last_review_id"); state["schema_version"] == cursorSchema && state["uid"] == w.owner && state["status"] == w.Status && validDocumentID(id) {
		s.AfterPath = "users/" + w.owner + "/" + queueCollection + "/" + id
	}
	rows, err := w.legacyPage(tx, s)
	if err != nil {
		return err
	}
	if len(rows) == reviewPage {
		w.next = path.Base(rows[len(rows)-1].Path)
	}
	sparse := slices.DeleteFunc(rows, func(r docstore.ScanRow) bool {
		_, impact := r.Fields["impact"]
		_, created := r.Fields["created_at"]
		return impact && created
	})
	return w.project(tx, sparse, true)
}

// Python repairs ranked rows before scanning by ID. Exclude those tombstones
// from this snapshot too, so they cannot push a sparse row past the cursor.
func (w *reviewWalk) legacyPage(tx docstore.TenantReadTx, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	stale := make(map[string]bool, len(w.repairs))
	for _, r := range w.repairs {
		stale[r.id] = true
	}
	var page []docstore.ScanRow
	for len(page) < reviewPage {
		scan.Limit = reviewPage - len(page)
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if !stale[path.Base(row.Path)] {
				page = append(page, row)
			}
		}
		if len(rows) < scan.Limit {
			break
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
	return page, nil
}

// Leave room for the cursor in the final transaction. Earlier chunks
// can safely survive a later failure because each repair checks its version.
func reviewBatches(w reviewWalk) iter.Seq[reviewWalk] {
	return func(yield func(reviewWalk) bool) {
		for len(w.repairs) >= repairBatch {
			batch := w
			batch.repairs, w.repairs = w.repairs[:repairBatch], w.repairs[repairBatch:]
			batch.clear, batch.next = false, ""
			if !yield(batch) {
				return
			}
		}
		if len(w.repairs) > 0 || w.clear || w.next != "" {
			yield(w)
		}
	}
}

func (w *reviewWalk) commit(tx *docstore.Tx) error {
	for _, r := range w.repairs {
		ref, err := docstore.Doc("users", w.owner, queueCollection, r.id)
		if err != nil {
			return err
		}
		if err = tx.UpdateAtVersion(ref, r.changes, r.version); err != nil {
			return err
		}
	}
	ref, err := docstore.Doc("users", w.owner, "memory_state", w.cursor)
	if err != nil {
		return err
	}
	if w.next != "" {
		return tx.Set(ref, fields{"schema_version": cursorSchema, "uid": w.owner, "status": w.Status, "last_review_id": w.next, "updated_at": w.now})
	}
	if w.clear {
		return tx.Delete(ref)
	}
	return nil
}

func (w *reviewWalk) project(tx docstore.TenantReadTx, rows []docstore.ScanRow, legacy bool) error {
	sources, err := queueSources(tx, rows)
	if err != nil {
		return err
	}
	links := make([][]string, len(rows))
	var ids []string
	for i, r := range rows {
		links[i] = append(reviewLinks(r.Fields), reviewLinks(sources[reviewID(r.Fields["fact_id"])].Fields)...)
		ids = append(ids, links[i]...)
	}
	removed, err := w.deletedLinks(tx, ids)
	if err != nil {
		return err
	}
	for i, r := range rows {
		if slices.ContainsFunc(links[i], func(id string) bool { return removed[id] || !docstore.StorableID(id) }) {
			if legacy && w.Status != "" {
				w.repairRow(r, r.Fields, true)
			}
			continue
		}
		w.appendReview(r, sources, legacy)
	}
	return nil
}

func (w *reviewWalk) appendReview(r docstore.ScanRow, sources map[string]docstore.Snapshot, legacy bool) {
	item := maps.Clone(r.Fields)
	if _, ok := item["review_id"]; !ok {
		item["review_id"] = path.Base(r.Path)
	}
	if item["authority"] == "canonical_memory" {
		id := reviewID(item["fact_id"])
		src := sources[id]
		reason := queueReason(w.owner, id, item, src)
		redactReview(item, id, reviewID(fields(item).object("candidate")["id"]), reason)
	}
	if w.Status != "" {
		w.repairRow(r, item, legacy)
	}
	id := reviewID(item["review_id"])
	if w.Status != "" && item["status"] != w.Status || w.seen[id] || !legacy && len(w.rows) >= w.Limit {
		return
	}
	if id != "" {
		w.seen[id] = true
	}
	w.rows = append(w.rows, item)
}

func (w *reviewWalk) repairRow(r docstore.ScanRow, item fields, legacy bool) {
	patch := fields{}
	if item["status"] == "tombstoned" && pendingReview(r.Fields) {
		prior, ok := r.Fields["previous_status"]
		if !ok {
			prior = r.Fields["status"]
		}
		resolved := r.Fields["resolved_at"]
		if resolved == nil {
			resolved = w.now
		}
		patch = fields{
			"status": "tombstoned", "previous_status": prior, "reason": item["reason"],
			"candidate": item["candidate"], "permitted_uses": []string{}, "resolved_at": resolved, "updated_at": w.now,
		}
	}
	if legacy {
		if _, ok := item["impact"]; !ok {
			patch["impact"] = 0.0
		}
		if _, ok := item["created_at"]; !ok {
			patch["created_at"] = time.Time{}
		}
	}
	if len(patch) > 0 && !r.UpdateTime.IsZero() {
		w.repairs = append(w.repairs, repair{path.Base(r.Path), r.UpdateTime, patch})
	}
}
