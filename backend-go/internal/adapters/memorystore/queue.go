package memorystore

import (
	"cmp"
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"maps"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const queueCollection = "memory_review_queue"
const queueSchema = "memory_review_legacy_scan_cursor.v1"

// Queue reads a ranked page and a rotating window of pre-ranking documents.
type Queue struct {
	Docs  *docstore.Store
	Clock clock.Clock
}

type queuePage struct {
	items   []productRow
	seen    map[string]bool
	repairs []queueRepair
	last    string
}

type queueRepair struct {
	row    docstore.ScanRow
	update productRow
}

// ReviewQueue commits the ranked repairs before selecting the legacy window.
func (s Queue) ReviewQueue(ctx context.Context, c apix.Call, q memories.QueueQuery) ([]map[string]any, error) {
	ranked, err := s.scanQueue(ctx, c, q, false, "")
	if err != nil {
		return nil, queueFailure(err)
	}
	legacy, err := s.legacyQueue(ctx, c, q)
	if err != nil {
		return nil, queueFailure(err)
	}
	for _, item := range legacy.items {
		ranked.add(item)
	}
	invalid := false
	slices.SortStableFunc(ranked.items, func(a, b productRow) int {
		order, ok := compareReviews(a, b)
		invalid = invalid || !ok
		return order
	})
	if invalid {
		return nil, queueFailure(errReviewValue)
	}
	items := ranked.items[:min(q.Limit, len(ranked.items))]
	for _, item := range items {
		if _, err = reviewValue(item); err != nil {
			return nil, queueFailure(err)
		}
	}
	return items, nil
}

func queueFailure(err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	return &apix.Error{Status: 500, Reason: apix.ReasonUnknown, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

// A persisted string only fails Python's tuple sort when comparison
// reaches that column and the other value has an incompatible type.
func compareReviews(a, b productRow) (int, bool) {
	for _, key := range []string{"impact", "created_at"} {
		x, y := a[key], b[key]
		sx := fields(a).text(key)
		sy := fields(b).text(key)
		var order int
		switch {
		case sx != "" || sy != "":
			if sx == "" || sy == "" {
				return 0, false
			}
			order = cmp.Compare(sy, sx)
		case key == "impact":
			left, _ := number(x)
			right, _ := number(y)
			order = cmp.Compare(right, left)
		default:
			left, _ := date(x)
			right, _ := date(y)
			order = right.Compare(left)
		}
		if order != 0 {
			return order, true
		}
	}
	return cmp.Compare(reviewID(b["review_id"]), reviewID(a["review_id"])), true
}

func (p *queuePage) add(item productRow) {
	if id := reviewID(item["review_id"]); id != "" {
		if p.seen[id] {
			return
		}
		p.seen[id] = true
	}
	p.items = append(p.items, item)
}

func (s Queue) scanQueue(ctx context.Context, c apix.Call, q memories.QueueQuery, legacy bool, after string) (queuePage, error) {
	var p queuePage
	uid := c.Tenant()
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		p = queuePage{items: []productRow{}, seen: map[string]bool{}}
		return p.scan(tx, uid, q, legacy, after)
	})
	if err != nil {
		return p, err
	}
	now := s.Clock.Now().UTC()
	for _, r := range p.repairs {
		if r.update["status"] == "tombstoned" {
			r.update["updated_at"] = now
			if r.update["resolved_at"] == nil {
				r.update["resolved_at"] = now
			}
		}
		ref, refErr := docstore.Doc("users", uid, queueCollection, path.Base(r.row.Path))
		if refErr != nil {
			return p, refErr
		}
		err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error { return tx.UpdateAtVersion(ref, r.update, r.row.UpdateTime) })
		if err != nil {
			return p, err
		}
	}
	return p, nil
}

func (p *queuePage) scan(tx docstore.TenantReadTx, uid string, q memories.QueueQuery, legacy bool, after string) error {
	scan := docstore.GroupScan{Collection: queueCollection, FullDocument: true, Limit: 100, DocumentIDDescending: true}
	if q.Status != "" {
		scan.Filters = []docstore.Filter{{Field: "status", Operator: "==", Value: q.Status}}
	}
	pages := 1
	if !legacy {
		scan.Orders = []docstore.ScanOrder{{Field: "impact", Descending: true}, {Field: "created_at", Descending: true}}
		scan.Limit = min(scan.Limit, q.Limit)
		pages = (q.Limit+scan.Limit-1)/scan.Limit + 2
	} else if after != "" {
		scan.AfterPath = "users/" + uid + "/" + queueCollection + "/" + after
	}
	for range pages {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return err
		}
		if legacy && len(rows) == scan.Limit {
			p.last = path.Base(rows[len(rows)-1].Path)
		}
		if err = p.project(tx, uid, q, legacy, rows); err != nil {
			return err
		}
		if legacy || len(p.items) >= q.Limit || len(rows) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return err
		}
	}
	return nil
}

func (p *queuePage) project(tx docstore.TenantReadTx, uid string, q memories.QueueQuery, legacy bool, rows []docstore.ScanRow) error {
	var selected []docstore.ScanRow
	var items []productRow
	for _, r := range rows {
		_, impact := r.Fields["impact"]
		_, created := r.Fields["created_at"]
		if legacy && impact && created {
			continue
		}
		item := maps.Clone(r.Fields)
		if _, ok := item["review_id"]; !ok {
			item["review_id"] = path.Base(r.Path)
		}
		selected = append(selected, r)
		items = append(items, item)
	}
	if err := projectReviews(tx, uid, items); err != nil {
		return err
	}
	for i, item := range items {
		if q.Status != "" {
			p.repair(selected[i], item, legacy)
			if item["status"] != q.Status {
				continue
			}
		}
		if legacy || len(p.items) < q.Limit {
			p.add(item)
		}
	}
	return nil
}

func (p *queuePage) repair(r docstore.ScanRow, item productRow, legacy bool) {
	raw := r.Fields
	update := productRow{}
	if raw["authority"] == "canonical_memory" && item["status"] == "tombstoned" && (raw["status"] == "pending" || raw["status"] == "pending_review") {
		previous, ok := raw["previous_status"]
		if !ok {
			previous = raw["status"]
		}
		update = productRow{"status": "tombstoned", "previous_status": previous, "reason": item["reason"], "candidate": item["candidate"], "permitted_uses": []string{}, "resolved_at": raw["resolved_at"]}
	}
	if legacy {
		if _, ok := raw["impact"]; !ok {
			update["impact"] = 0.0
		}
		if _, ok := raw["created_at"]; !ok {
			update["created_at"] = time.Time{}
		}
	}
	if len(update) > 0 && !r.UpdateTime.IsZero() {
		p.repairs = append(p.repairs, queueRepair{r, update})
	}
}

func (s Queue) legacyQueue(ctx context.Context, c apix.Call, q memories.QueueQuery) (queuePage, error) {
	uid := c.Tenant()
	key := fmt.Sprintf("review_queue_legacy_scan_%.8x", sha256.Sum256([]byte(q.Status)))
	ref, err := docstore.Doc("users", uid, "memory_state", key)
	if err != nil {
		return queuePage{}, err
	}
	var prior string
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		prior = ""
		var raw fields
		ok, e := tx.Get(ref, &raw)
		if e != nil || !ok {
			return e
		}
		if raw["schema_version"] != queueSchema || raw["uid"] != uid || raw["status"] != q.Status || !docstore.ValidSegment(raw.text("last_review_id")) {
			return tx.Delete(ref)
		}
		prior = raw.text("last_review_id")
		return nil
	})
	if err != nil {
		return queuePage{}, err
	}
	page, err := s.scanQueue(ctx, c, q, true, prior)
	if err != nil || (page.last == "" && prior == "") {
		return page, err
	}
	err = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		if page.last == "" {
			return tx.Delete(ref)
		}
		return tx.Set(ref, productRow{"schema_version": queueSchema, "uid": uid, "status": q.Status, "last_review_id": page.last, "updated_at": s.Clock.Now().UTC()})
	})
	return page, err
}
