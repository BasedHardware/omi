package memorystore

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type productRow = map[string]any

// mcpMemory is deliberately narrower than a review document. Only validated
// canonical rows with an independently active source are eligible. No proof,
// device, moderation, evidence text or index content is returned.
func mcpMemory(uid, id string, raw productRow, q mcpoauth.ReadQuery) (productRow, bool) {
	source, ok := decodeReviewSource(raw)
	if !ok || !source.active || source.owner != uid || source.id != id || !mcpVisible(raw, id, q.Now) {
		return nil, false
	}
	f := fields(raw)
	promotion := f.object("promotion")
	tier := mcpTier(f, promotion, q.ReviewArchive)
	if tier == "" {
		return nil, false
	}
	category := promotion.text("category")
	if category == "" {
		category = "interesting"
	}
	captured, _ := date(raw["captured_at"])
	updated, _ := date(raw["updated_at"])
	result := productRow{"id": id, "content": f.text("content"), "category": category, "created_at": captured, "updated_at": updated,
		"memory_tier": tier, "manually_added": f.flag("user_asserted"), "reviewed": promotion["reviewed"] == true,
		"source_at": nil, "extracted_at": nil, "capture_confidence": nil, "veracity": nil}
	evidence, ok := raw["evidence"].([]any)
	if !ok {
		return result, true
	}
	for _, v := range evidence {
		e, valid := v.(productRow)
		if !valid {
			continue
		}
		if e["source_state"] != nil && e["source_state"] != "active" {
			continue
		}
		for k, out := range map[string]string{"captured_at": "source_at", "extracted_at": "extracted_at"} {
			t, valid := date(e[k])
			prev, found := result[out].(time.Time)
			if valid && (!found || t.Before(prev)) {
				result[out] = t
			}
		}
	}
	return result, true
}

func mcpTier(f, promotion fields, reviewArchive bool) string {
	tier := f.text("tier")
	if tier == "archive" {
		// Python projects historical undecided Review archives as short-term.
		// Every other archive remains outside the default-memory grant.
		if !reviewArchive || promotion["route"] != "review" {
			return ""
		}
		tier = "short_term"
	}
	return tier
}

func mcpVisible(f fields, id string, now time.Time) bool {
	if f["source_state"] != "active" || f["processing_state"] != "processed" || f["is_locked"] != nil && f["is_locked"] != false || f["deleted"] != nil && f["deleted"] != false || f["superseded_by"] != nil {
		return false
	}
	if canonical := f.text("canonical_memory_id"); canonical != "" && canonical != id {
		return false
	}
	if !allowedMCPPolicy(f) {
		return false
	}
	if start, ok := date(f["valid_from"]); ok && start.After(now) {
		return false
	}
	if end, ok := date(f["valid_to"]); ok && !end.After(now) {
		return false
	}
	// Active short-term rows remain readable until lifecycle adjudication.
	return true
}

// Mirror product_memory._base_policy_checks for both search and list.
// include_sensitive cannot opt into any restricted label.
func allowedMCPPolicy(f fields) bool {
	if !f.enum("visibility", "private public shared") {
		return false
	}
	p := f.object("promotion")
	for _, key := range []string{"hidden", "suppressed", "chat_deleted", "pre_pairing_quarantined", "is_locked"} {
		if p[key] != nil && p[key] != false {
			return false
		}
	}
	if p["home_hidden_reason"] == "pre_account_untrusted_capture" || p["user_review"] != nil && p["user_review"] != true {
		return false
	}
	for _, label := range mcpLabels(f) {
		switch label {
		case "credential", "secret", "financial", "health", "intimate", "minor", "minors", "workplace_confidential", "identity_authentication":
			return false
		}
	}
	return true
}

// decodeReviewSource already validated the element types.
func mcpLabels(f fields) []string {
	if ss, ok := f["sensitivity_labels"].([]string); ok {
		return ss
	}
	var labels []string
	raw, ok := f["sensitivity_labels"].([]any)
	if !ok {
		return nil
	}
	for _, v := range raw {
		if s, ok := v.(string); ok {
			labels = append(labels, s)
		}
	}
	return labels
}

func mcpWindow(tx docstore.TenantReadTx, n int) ([]docstore.ScanRow, error) {
	return tx.ScanChildren(nil, docstore.GroupScan{Collection: "memory_items", Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}, Limit: n, FullDocument: true})
}

func mcpFilters(q mcpoauth.ReadQuery) productRow {
	cats := append([]string{}, q.Categories...)
	slices.Sort(cats)
	f := productRow{"categories": cats, "sort": q.Sort, "reviewed": q.Reviewed, "manually_added": q.Manual, "updated_after": q.Updated, "include_activity": q.Activity, "include_sensitive": q.Sensitive}
	return f
}

func mcpMatches(q mcpoauth.ReadQuery, r productRow, f fields) bool {
	if q.Manual != nil && r["manually_added"] != *q.Manual || q.Reviewed != nil && r["reviewed"] != *q.Reviewed {
		return false
	}
	if q.Updated != nil && memoryTime(r, "updated_at").Before(*q.Updated) {
		return false
	}
	if !q.Activity && mcpActivity(f) {
		return false
	}
	if !q.Sensitive && (len(mcpLabels(f)) != 0 || protectedMemory(f)) {
		return false
	}
	return len(q.Categories) == 0 || slices.Contains(q.Categories, fields(r).text("category"))
}

func protectedMemory(f fields) bool {
	switch strings.ToLower(f.text("data_protection_level")) {
	case "", "standard", "none":
		return false
	}
	return true
}

func mcpActivity(f fields) bool {
	p := f.object("promotion")
	if p["is_activity"] == true || p["category"] == "activity" {
		return true
	}
	tags, ok := p["tags"].([]any)
	if !ok {
		tags = nil
	}
	for _, v := range append(slices.Clone(tags), f["source"], f["source_type"]) {
		if tag, ok := v.(string); ok {
			switch strings.ToLower(tag) {
			case "activity", "focus", "screen", "screen_activity", "rewind", "distraction", "distracted":
				return true
			}
		}
	}
	content := strings.ToLower(strings.TrimSpace(f.text("content")))
	return strings.HasPrefix(content, "focused on ") || strings.HasPrefix(content, "distracted on ") || strings.HasPrefix(content, "viewing ")
}

func mcpOrder(rows []productRow, sort string) {
	slices.SortStableFunc(rows, func(a, b productRow) int {
		if sort == "manual_first" && a["manually_added"] != b["manually_added"] {
			if a["manually_added"] == true {
				return -1
			}
			return 1
		}
		key := "updated_at"
		if sort == "created_desc" {
			key = "created_at"
		}
		return memoryTime(b, key).Compare(memoryTime(a, key))
	})
}

func memoryWindow(q mcpoauth.ReadQuery, uid string) (int, int, int, error) {
	start, size, offset := 0, min(200, max(100, 3*q.Limit)), q.Offset
	if q.Cursor == "" {
		return start, size, offset, nil
	}
	p, err := mcpoauth.Position(q.Cursor, uid, "get_memories", mcpFilters(q))
	if err != nil {
		return 0, 0, 0, err
	}
	integer := func(k string, ceiling int) int {
		v, ok := p[k].(float64)
		if !ok || v < 0 || v > float64(ceiling) || v != float64(int(v)) {
			return -1
		}
		return int(v)
	}
	offset = integer("offset", 100000)
	if p["window"] != nil {
		start, size = integer("window", 4999), integer("window_limit", 200)
	}
	if offset < 0 || start < 0 || size <= 0 || p["uml"] != nil {
		return 0, 0, 0, mcpoauth.ReadError(400, "Invalid cursor")
	}
	return start, size, offset, nil
}

// MCPList reads bounded newest-updated source windows. A full raw window
// always permits continuation, even when filtering removed its last row.
func (s *Store) MCPList(ctx context.Context, c apix.Call, q mcpoauth.ReadQuery) (map[string]any, error) {
	if (q.Sort == "updated_desc" || q.Sort == "scoring_desc") && q.Updated == nil && q.Reviewed == nil && q.Manual == nil && len(q.Categories) == 0 {
		return s.mcpNaturalPage(ctx, c, q)
	}
	uid := c.Tenant()
	start, size, offset, err := memoryWindow(q, uid)
	if err != nil {
		return nil, err
	}
	size = min(size, 5000-start)
	var matches []productRow
	var count int
	err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var e error
		matches, count, e = readMCPWindow(tx, uid, q, start, size)
		return e
	})
	if err != nil {
		return nil, err
	}
	mcpOrder(matches, q.Sort)
	end := min(len(matches), offset+q.Limit)
	page := append([]productRow{}, matches[min(offset, end):end]...)
	more := end < len(matches)
	older := count == size && start+size < 5000
	out := productRow{"memories": page, "returned_count": len(page), "has_more": more || older, "offset": offset, "limit": q.Limit,
		"more_in_window": more, "more_in_window_known": true, "sort": q.Sort, "scanned_count": count, "matched_count": len(matches),
		"source_window_start": start, "source_window_limit": size, "scan_truncated": older, "include_activity": q.Activity, "include_sensitive": q.Sensitive}
	out["coverage"] = "Canonical memories ordered within a bounded newest-updated source window. Global ordering and exhaustion are unknown."
	if more || older {
		pos := productRow{"offset": end}
		if !more {
			start += size
			pos["offset"] = 0
		}
		if start != 0 {
			pos["window"] = start
			pos["window_limit"] = size
		}
		out["next_cursor"] = mcpoauth.ListCursor(uid, "get_memories", mcpFilters(q), pos)
	}
	return out, nil
}

func memoryTime(r productRow, k string) time.Time { t, _ := date(r[k]); return t }

func readMCPWindow(tx docstore.TenantReadTx, uid string, q mcpoauth.ReadQuery, start, size int) ([]productRow, int, error) {
	var matches []productRow
	count := 0
	scan := docstore.GroupScan{Collection: "memory_items", Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}, FullDocument: true}

	for left := start + size; left > 0; {
		scan.Limit = min(500, left)
		rows, e := tx.ScanChildren(nil, scan)
		if e != nil {
			return nil, 0, e
		}
		for i, r := range rows {
			if start+size-left+i < start {
				continue
			}
			count++
			id := r.Path[strings.LastIndexByte(r.Path, '/')+1:]
			if row, ok := mcpMemory(uid, id, r.Fields, q); ok && mcpMatches(q, row, r.Fields) {
				matches = append(matches, row)
			}
		}
		left -= len(rows)
		if len(rows) < scan.Limit || left == 0 {
			break
		}
		scan, e = scan.AfterRow(rows[len(rows)-1])
		if e != nil {
			return nil, 0, e
		}
	}
	return matches, count, nil
}
