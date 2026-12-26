package memorystore

import (
	"cmp"
	"context"
	"errors"
	"maps"
	"path"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Search uses the authoritative collection, including lineage targets that
// would fall outside a list cursor's keyset window.
func (s *Product) Search(ctx context.Context, c apix.Call, q memories.SearchQuery) (memories.SearchPage, error) {
	var page memories.SearchPage
	uid := c.Tenant()
	if s.ReadBudget <= 0 {
		return page, searchBusy()
	}
	ctx, cancel := context.WithTimeout(ctx, s.ReadBudget)
	defer cancel()
	var remaining int
	if err := s.authorizeSearch(ctx, c, &remaining); err != nil {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return page, searchBusy()
		}
		return page, err
	}
	if q.Naive {
		return page, listBad("as_of must be timezone-aware")
	}
	if !s.take() {
		return page, &apix.Error{Status: 503, Reason: memories.HistoryFailure, Detail: "Memory read admission exhausted", Header: map[string]string{"Retry-After": "1"}}
	}
	defer s.release()
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		rows, truncated, err := s.searchRows(tx, uid, remaining)
		if err != nil {
			return err
		}
		page.Truncated = truncated
		page.Body = searchResponse(uid, q, rows)
		return nil
	})
	if errors.Is(err, context.DeadlineExceeded) {
		return page, searchBusy()
	}
	return page, err
}

func searchBusy() error {
	return &apix.Error{Status: 503, Reason: memories.HistoryFailure, Detail: "memory_search_busy", Header: map[string]string{"Retry-After": "1"}}
}

const searchWindow = 5000

func (s *Product) searchRows(tx docstore.TenantReadTx, uid string, remaining int) ([]productRow, bool, error) {
	w := listWalk{uid: uid, q: memories.ListQuery{Scope: "all", Limit: searchWindow}, remaining: remaining}
	capRows := s.SearchScanRows
	canonical, used, truncated, err := searchCanonical(tx, uid, w.remaining, capRows)
	if err != nil {
		return nil, false, err
	}
	slots, err := s.searchSurvivors(canonical, w.q)
	if err != nil {
		return nil, false, err
	}
	if !truncated {
		var legacy []listSlot
		legacy, truncated, err = s.searchLegacy(tx, &w, used, capRows)
		if err != nil {
			return nil, false, err
		}
		slots = append(slots, legacy...)
	}
	slices.SortStableFunc(slots, func(a, b listSlot) int { return a.at.compare(b.at) })
	slots = slots[:min(len(slots), searchWindow)]
	page := memories.HistoryPage{}
	skip := 0
	if err := appendVisible(tx, &page, slots, &skip); err != nil {
		return nil, false, err
	}
	return page.Rows, truncated || len(slots) == searchWindow && len(page.Rows) < searchWindow, nil
}

func searchCanonical(tx docstore.TenantReadTx, uid string, remaining, capRows int) (map[string]fields, int, bool, error) {
	all := map[string]fields{}
	scan := docstore.GroupScan{Collection: "memory_items", FullDocument: true}
	// Reserve the second half for the legacy index and source checks.
	limit := remaining
	if capRows > 0 {
		limit = min(limit, max(1, (capRows-1)/2))
	}
	used := 0
	for {
		scan.Limit = min(remaining-used+1, 500)
		if capRows > 0 {
			scan.Limit = min(scan.Limit, limit-used)
		}
		if scan.Limit == 0 {
			return all, used, true, nil
		}
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, 0, false, err
		}
		used += len(rows)
		if used > remaining {
			return nil, 0, false, searchBusy()
		}
		for _, r := range rows {
			src, ok := decodeReviewSource(r.Fields)
			if !ok || src.owner != uid {
				return nil, 0, false, historyUnavailable("Canonical memory unavailable")
			}
			all[src.id] = r.Fields
		}
		if len(rows) < scan.Limit {
			return all, used, false, nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, 0, false, err
		}
	}
}

func (s *Product) searchLegacy(tx docstore.TenantReadTx, w *listWalk, used, capRows int) ([]listSlot, bool, error) {
	allowance := 2 * (searchWindow + 2000)
	if capRows > 0 {
		allowance = 2 * min(searchWindow, (capRows-used)/5)
	}
	index := map[string]memoryPoint{}
	scanned := 0
	for _, field := range []string{"updated_at", "created_at"} {
		n, err := searchIndex(tx, field, min(allowance-scanned, w.remaining-used-scanned+1), index)
		if err != nil {
			return nil, false, err
		}
		scanned += n
		if used+scanned > w.remaining {
			return nil, false, searchBusy()
		}
	}
	used += scanned
	truncated := capRows > 0 && scanned >= allowance
	points := slices.Collect(maps.Values(index))
	slices.SortFunc(points, memoryPoint.compare)
	points = points[:min(len(points), searchWindow)]
	if capRows > 0 && len(points) > (capRows-used)/2 {
		points = points[:(capRows-used)/2]
		truncated = true
	}
	slots, err := legacyCandidates(tx, points)
	if err != nil {
		return nil, false, err
	}
	used += 2 * len(points)
	if capRows > 0 && len(slots) >= capRows-used {
		slots = slots[:min(len(slots), max(0, capRows-used))]
		truncated = true
	}
	if used+len(slots) > w.remaining {
		return nil, false, searchBusy()
	}
	for chunk := range slices.Chunk(slots, 500) {
		var ids []string
		for _, slot := range chunk {
			ids = append(ids, slot.at.ID)
		}
		docs, err := tx.GetMany("memories", ids)
		if err != nil {
			return nil, false, err
		}
		for i, d := range docs {
			chunk[i].row, chunk[i].links = s.listLegacy(w, chunk[i].at, d.Fields)
		}
	}
	return slices.DeleteFunc(slots, func(v listSlot) bool { return v.row == nil }), truncated, nil
}

func searchIndex(tx docstore.TenantReadTx, field string, limit int, index map[string]memoryPoint) (int, error) {
	scan := docstore.GroupScan{Collection: "memories", Fields: strings.Fields("updated_at created_at user_review invalid_at visibility capture_device_ids pre_pairing_quarantined home_hidden_reason hidden suppressed"), Orders: []docstore.ScanOrder{{Field: field, Descending: true}}, DocumentIDDescending: true}
	n, visible := 0, 0
	for n < limit && n < searchWindow+2000 && visible < searchWindow {
		scan.Limit = min(500, limit-n)
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return 0, err
		}
		n += len(rows)
		visible += indexSearchRows(rows, index)
		if len(rows) < scan.Limit {
			break
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return 0, err
		}
	}
	return n, nil
}

func searchRoot(id string, all map[string]fields, roots map[string]string) string {
	var path []string
	pos := map[string]int{}
	for roots[id] == "" {
		if i, seen := pos[id]; seen {
			id = slices.Min(path[i:])
			break
		}
		pos[id] = len(path)
		path = append(path, id)
		f := all[id]
		next := strings.TrimSpace(cmp.Or(f.text("canonical_memory_id"), f.text("superseded_by")))
		if next == "" || next == id {
			break
		}
		id = next
	}
	root := cmp.Or(roots[id], id)
	for _, key := range path {
		roots[key] = root
	}
	return root
}

func (s *Product) searchSurvivors(all map[string]fields, q memories.ListQuery) ([]listSlot, error) {
	roots := map[string]string{}
	winners := map[string]fields{}
	first := map[string]memoryPoint{}
	for id, f := range all {
		if f["processing_state"] != "processed" || !s.listVisible(f, q) {
			continue
		}
		root := searchRoot(id, all, roots)
		if at := historyPoint(f); first[root].ID == "" || at.compare(first[root]) < 0 {
			first[root] = at
		}
		if old := winners[root]; old == nil || precedes(f, old, root) {
			winners[root] = f
		}
	}
	slots := make([]listSlot, 0, len(winners))
	for root, f := range winners {
		if !historyPromotion(f.object("promotion")) {
			return nil, historyUnavailable("Canonical memory unavailable")
		}
		row, links := historyRow(f, s.ReviewArchive)
		slots = append(slots, listSlot{at: first[root], row: row, links: links})
	}
	slices.SortFunc(slots, func(a, b listSlot) int { return a.at.compare(b.at) })
	slots = slots[:min(len(slots), searchWindow)]
	for i, slot := range slots {
		slots[i].at = historyPoint(all[fields(slot.row).text("id")])
	}
	return slots, nil
}

func searchMatcher(query string) func(string) bool {
	words := strings.Fields(strings.NewReplacer(".", " ", ", ", " ").Replace(strings.ToLower(query)))
	long := func(w string) bool { return utf8.RuneCountInString(w) > 2 }
	if slices.ContainsFunc(words, long) {
		words = slices.DeleteFunc(words, func(w string) bool { return !long(w) })
	}
	empty := strings.TrimSpace(query) == ""
	return func(content string) bool {
		if empty {
			return true
		}
		text := strings.ToLower(content)
		return slices.ContainsFunc(words, func(word string) bool { return strings.Contains(text, word) })
	}
}

func searchResponse(uid string, q memories.SearchQuery, rows []productRow) productRow {
	matches := searchMatcher(q.Query)
	items := []productRow{}
	total := 0
	for _, row := range rows {
		if row["is_locked"] == true || row["memory_tier"] == "archive" || row["invalid_at"] != nil || row["user_review"] == false || !matches(fields(row).text("content")) {
			continue
		}
		total++
		if total <= q.Offset || len(items) >= q.Limit {
			continue
		}
		items = append(items, searchItem(row))
	}
	return productRow{"uid": uid, "query": q.Query, "items": items, "total_count": total, "returned_count": len(items), "limit": q.Limit, "offset": q.Offset, "archive_default_visible": false,
		"policy":           productRow{"consumer": "omi_chat", "app_has_default_memory_grant": true, "archive_capability": false, "raw_provenance_capability": false},
		"global_read_gate": searchDecision(true, ""), "rollout": searchDecision(false, "")}
}

func searchItem(row productRow) productRow {
	var source any
	if evidence, ok := row["evidence"].([]productRow); ok && len(evidence) > 0 {
		source = evidence[0]["source_id"]
		for _, e := range evidence {
			for _, k := range []string{"captured_at", "created_at"} {
				if v, ok := e[k].(string); ok {
					e[k] = strings.TrimSuffix(v, "+00:00") + "Z"
				}
			}
		}
	}
	return productRow{"memory_id": row["id"], "memory_layer": "product_memory", "tier": row["memory_tier"], "content": row["content"],
		"lifecycle_status": "active", "processing_state": "processed", "confidence": nil, "visibility": row["visibility"],
		"visibility_source": "universal_memory_service", "source": source, "date": row["updated_at"], "evidence": row["evidence"],
		"agent_use": "default_access_memory", "access_reason": "default_memory_allowed", "superseded_by": nil}
}

func legacyCandidates(tx docstore.TenantReadTx, points []memoryPoint) ([]listSlot, error) {
	var slots []listSlot
	for chunk := range slices.Chunk(points, 500) {
		var ids []string
		var candidates []listSlot
		for _, at := range chunk {
			ids = append(ids, at.ID)
			candidates = append(candidates, listSlot{at: at, row: productRow{}})
		}
		if err := excludeLegacy(tx, ids, candidates, nil); err != nil {
			return nil, err
		}

		for _, slot := range candidates {
			if slot.row != nil {
				slots = append(slots, slot)
			}
		}
	}
	return slots, nil
}

func indexSearchRows(rows []docstore.ScanRow, index map[string]memoryPoint) int {
	visible := 0
	for _, r := range rows {
		f := fields(r.Fields)
		if f["user_review"] == false || f["invalid_at"] != nil {
			continue
		}
		visible++
		if f.flag("hidden") || f.flag("suppressed") || f.flag("pre_pairing_quarantined") || f["home_hidden_reason"] == "pre_account_untrusted_capture" {
			continue
		}
		stamp, ok := date(f["updated_at"])
		if !ok {
			stamp, ok = date(f["created_at"])
		}
		if ok {
			id := path.Base(r.Path)
			index[id] = memoryPoint{ID: id, Stamp: stamp}
		}
	}
	return visible
}
