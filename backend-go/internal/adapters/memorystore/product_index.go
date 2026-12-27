package memorystore

import (
	"path"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Both branches resume from the same merged frontier. Charge all reads,
// including rows beyond the prefix that will be read again on the next page.
func (s *Product) scanList(tx docstore.TenantReadTx, w *listWalk, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	if scan.Collection != "memory_items" || !s.IndexedListReads || w.q.Archive {
		rows, err := tx.ScanChildren(nil, scan)
		w.documents -= len(rows)
		return rows, err
	}
	tiers := []string{"short_term", "long_term"}
	if s.ReviewArchive {
		tiers = append(tiers, "archive")
	}
	scan.Filters = []docstore.Filter{
		{Field: "status", Operator: "==", Value: "active"},
		{Field: "source_state", Operator: "==", Value: "active"},
		{Field: "processing_state", Operator: "==", Value: "pending"},
		{Field: "tier", Operator: "==", Value: "short_term"},
		{Field: "promotion.required", Operator: "==", Value: true},
	}
	pending, err := tx.ScanChildren(nil, scan)
	if err != nil {
		return nil, err
	}
	w.documents -= len(pending)
	if w.documents < 0 {
		return []docstore.ScanRow{}, nil
	}
	scan.Filters = []docstore.Filter{
		{Field: "status", Operator: "==", Value: "active"},
		{Field: "source_state", Operator: "in", Value: []string{"active", "missing"}},
		{Field: "processing_state", Operator: "==", Value: "processed"},
		{Field: "tier", Operator: "in", Value: tiers},
	}
	processed, err := tx.ScanChildren(nil, scan)
	if err != nil {
		return nil, err
	}
	w.documents -= len(processed)
	rows := slices.Concat(pending, processed)
	point := func(r docstore.ScanRow) memoryPoint {
		stamp, _ := date(r.Fields["updated_at"])
		return memoryPoint{Stamp: stamp, ID: path.Base(r.Path)}
	}
	slices.SortFunc(rows, func(a, b docstore.ScanRow) int { return point(a).compare(point(b)) })
	return rows[:min(len(rows), scan.Limit)], nil
}

// Offset reads cap raw canonical slots separately from each legacy
// ordering. A short historical window can spend 2000 extra hidden rows.
// Grow the candidate prefix only after the previous demand was met.
func (st *listStream) offsetLimit(i, needed int) int {
	if i == 0 {
		if st.scanned == st.visible && st.visible < needed {
			return min(50, needed-st.visible)
		}
		return min(50, max(4000, needed)-st.scanned)
	}
	if st.target == 0 {
		st.target = needed
	}
	for st.visible >= st.target {
		if st.target == 5000 {
			return 0
		}
		st.target = min(5000, 2*st.target)
	}
	return min(50, st.target+2000-st.scanned, 5000-st.visible)
}

func (w *listWalk) canonicalShort() bool {
	st := w.streams[0]
	needed := w.q.Offset + w.q.Limit
	return !w.cursorMode && st.scanned >= max(4000, needed) && st.visible < needed
}

func indexVisible(f fields) bool {
	return f["user_review"] != false && f["invalid_at"] == nil &&
		f["hidden"] != true && f["suppressed"] != true && f["pre_pairing_quarantined"] != true && f["home_hidden_reason"] != "pre_account_untrusted_capture"
}

func (st *listStream) countVisible(i int, slot listSlot, f fields) {
	if i == 0 && slot.row != nil || i != 0 && indexVisible(f) {
		st.visible++
	}
}

func (s *Product) refillList(tx docstore.TenantReadTx, w *listWalk, i int) error {
	st := &w.streams[i]
	field := memorySources()[i].order
	scan := docstore.GroupScan{Collection: "memories", FullDocument: true, Limit: 50, Orders: []docstore.ScanOrder{{Field: field, Descending: true}}}
	if i == 0 {
		scan.Collection = "memory_items"
		if st.after.ID == "" {
			scan.Limit = min(50, w.q.Limit+1)
		}
	}
	if !w.cursorMode {
		scan.Limit = st.offsetLimit(i, w.q.Offset+w.q.Limit)
		if scan.Limit == 0 {
			st.done = true
			return nil
		}
	}
	if s.windowed(w, i) {
		scan.Limit = w.q.Limit
	}
	st.fetched = true
	rows, err := s.scanList(tx, w, memoryAfter(scan, w.uid, st.after))
	if err != nil {
		return err
	}
	if w.documents < 0 {
		return nil
	}
	st.scanned += len(rows)
	st.tail = len(rows) < scan.Limit
	st.done = len(rows) == 0
	return s.projectList(tx, w, i, field, rows)
}
