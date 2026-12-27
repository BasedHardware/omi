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
