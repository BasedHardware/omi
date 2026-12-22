package memorystore

import (
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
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
	if q.HostedMemory {
		// Hosted lists derive all timestamps from the same visible evidence as provenance.
		return result, true
	}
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
	f := productRow{"categories": cats, "sort": q.Sort, "reviewed": q.Reviewed, "manually_added": q.Manual, "updated_after": mcpoauth.ISOStamp(q.Updated), "include_activity": q.Activity, "include_sensitive": q.Sensitive}
	if q.Fields != nil {
		f["fields"] = q.Fields
	}
	if q.IncludeEvidence {
		f["include_evidence"] = true
	}
	if q.ExcludeBackfill {
		f["exclude_backfill"] = true
	}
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
	if p["is_activity"] == true || p["category"] == "activity" || f["is_activity"] == true || f["category"] == "activity" {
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

func memoryTime(r productRow, k string) time.Time { t, _ := date(r[k]); return t }
