package memorystore

import (
	"cmp"
	"encoding/json"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Product) listCanonical(tx docstore.TenantReadTx, w *listWalk, id string, f fields) (productRow, []string, error) {
	src, valid := decodeReviewSource(f)
	if !valid || src.id != id {
		return nil, nil, nil
	}
	if src.owner != w.uid {
		return nil, nil, historyUnavailable("Canonical memory unavailable")
	}
	if !s.listVisible(f, w.q) {
		return nil, nil, nil
	}
	hidden, err := s.lineageHidden(tx, w, f)
	if err != nil || hidden {
		return nil, nil, err
	}
	if !historyPromotion(f.object("promotion")) {
		return nil, nil, historyUnavailable("Canonical memory unavailable")
	}
	row, links := historyRow(f, s.ReviewArchive)
	if f["ledger_schema_version"] == nil {
		row["kind"], row["subject_scope"], row["ledger_status"] = nil, nil, nil
	}
	if w.q.OwnSensitive && restrictedLabels(f) {
		row["owner_only"], row["arguments"] = true, productRow{}
		if evidence, ok := row["evidence"].([]productRow); ok {
			for _, e := range evidence {
				e["quote_refs"] = []productRow{}
			}
		}
	}
	preview(row)
	return row, links, nil
}

func (s *Product) listVisible(f fields, q memories.ListQuery) bool {
	if f["status"] != "active" || !matchesDevice(f, q, false) {
		return false
	}
	p := f.object("promotion")
	if p["user_review"] == false || !labelsAllow(f, q.OwnSensitive) {
		return false
	}
	if f["processing_state"] == "pending" && f["tier"] == "short_term" && f["source_state"] == "active" && p["required"] == true {
		return true
	}
	if f["processing_state"] == "blocked" || f["source_state"] == "tombstoned" || f["source_state"] == "purged" || !f.enum("visibility", "public private shared") {
		return false
	}
	if p["home_hidden_reason"] == "pre_account_untrusted_capture" || p["pre_pairing_quarantined"] == true || p["chat_deleted"] == true || p["hidden"] == true || p["suppressed"] == true {
		return false
	}
	if f["tier"] == "archive" && q.Archive {
		return true
	}
	return f["processing_state"] == "processed" && mcpTier(f, p, s.ReviewArchive) != ""
}

func (s *Product) lineageHidden(tx docstore.TenantReadTx, w *listWalk, item fields) (bool, error) {
	current := item
	ids := []string{item.text("memory_id")}
	root := ids[0]
	var candidates []fields
	for range 12 {
		id := strings.TrimSpace(cmp.Or(current.text("canonical_memory_id"), current.text("superseded_by")))
		if id == "" || id == current["memory_id"] || !validDocumentID(id) {
			break
		}
		if at := slices.Index(ids, id); at >= 0 {
			root = slices.Min(ids[at:])
			break
		}
		raw, exists, err := s.lineageTarget(tx, w, id)
		if err != nil || w.exhausted() {
			return true, err
		}
		if !exists {
			root = id
			break
		}
		src, ok := decodeReviewSource(raw)
		if !ok || src.owner != w.uid || src.id != id {
			break
		}
		ids = append(ids, id)
		current, root = raw, id
		if s.listVisible(current, w.q) {
			candidates = append(candidates, current)
		}
	}
	for _, f := range candidates {
		if precedes(f, item, root) {
			return true, nil
		}
	}
	return false, nil
}
func precedes(a, b fields, root string) bool {
	if (a["tier"] == "long_term") != (b["tier"] == "long_term") {
		return a["tier"] == "long_term"
	}
	if a["memory_id"] == root || b["memory_id"] == root {
		return a["memory_id"] == root
	}
	return historyPoint(a).compare(historyPoint(b)) < 0
}
func preview(row productRow) {
	if row["is_locked"] == true {
		content := []rune(fields(row).text("content"))
		if len(content) > 70 {
			row["content"] = string(content[:70]) + "..."
		}
	}
}

func (s *Product) listLegacy(w *listWalk, at memoryPoint, f fields) (productRow, []string) {
	if !w.cursorMode && f.text("id") != at.ID {
		return nil, nil
	}
	if uid, exists := f["uid"]; exists && uid != w.uid {
		return nil, nil
	}
	if f["invalid_at"] != nil || f["user_review"] == false {
		return nil, nil
	}
	return s.readLegacy(w, at, f)
}

func (s *Product) readLegacy(w *listWalk, at memoryPoint, f fields) (productRow, []string) {
	if f["hidden"] == true || f["suppressed"] == true || f["pre_pairing_quarantined"] == true || f["home_hidden_reason"] == "pre_account_untrusted_capture" {
		return nil, nil
	}
	if _, ok := f["visibility"]; !ok {
		f["visibility"] = "public"
	}
	if !f.enum("visibility", "public private shared") || !isString(f["content"]) {
		return nil, nil
	}
	created, ok := date(f["created_at"])
	if !ok {
		return nil, nil
	}
	if f["data_protection_level"] == "enhanced" {
		b, err := s.Codec.Open(w.uid, f.text("content"))
		if err != nil {
			return nil, nil
		}
		f["content"] = string(b)
		if encoded, ok := f["evidence"].(string); ok {
			raw, openErr := s.Codec.Open(w.uid, encoded)
			var evidence []any
			if openErr != nil || json.Unmarshal(raw, &evidence) != nil {
				return nil, nil
			}
			f["evidence"] = evidence
		}
	}
	if !matchesDevice(f, w.q, true) {
		return nil, nil
	}
	return legacyWire(w.uid, at, f, created)
}

func legacyWire(uid string, at memoryPoint, f fields, created time.Time) (productRow, []string) {
	if !validLegacy(f) {
		return nil, nil
	}
	if f["updated_at"] == nil {
		at.Stamp = created
	}
	base := fields{"uid": uid, "memory_id": at.ID, "tier": "long_term", "content": f["content"], "captured_at": created, "updated_at": at.Stamp, "visibility": f["visibility"]}
	row, _ := historyRow(base, false)
	row["valid_at"], row["kind"], row["subject_scope"], row["ledger_status"] = nil, nil, nil, nil
	legacyAttributes(row, f)
	var links []string
	if id := f.text("conversation_id"); id != "" {
		links = append(links, id)
	}
	if evidence, ok := f["evidence"].([]any); ok && len(evidence) > 0 {
		refs, ok := legacyEvidence(row, evidence, created)
		if !ok {
			return nil, nil
		}
		links = append(links, refs...)
	}
	preview(row)
	return row, links
}

func legacyAttributes(row productRow, f fields) {
	category := historyCategory(f.text("category"))
	switch category {
	case "interesting", "manual", "workflow":
	default:
		category = "system"
	}
	row["category"] = category
	for k := range strings.FieldsSeq(legacyFlags) {
		row[k] = f.flag(k)
	}
	if weight, ok := integer(f["curation_weight"]); ok {
		row["curation_weight"] = weight
	}
	for k := range strings.FieldsSeq("headline predicate subject_entity_id subject_attribution object_entity_ids arguments qualifiers tags durability uncertainty_reasons conversation_id scoring app_id data_protection_level superseded_by canonical_memory_id ledger_status primary_capture_device capture_device_ids ledger_schema_version kind subject_scope slot body trigger_condition write_reason") {
		if f[k] != nil {
			row[k] = f[k]
		}
	}
	if review, ok := boolean(f["user_review"]); ok {
		row["user_review"] = review
	}
	for _, k := range []string{"valid_at", "valid_to"} {
		if v, ok := date(f[k]); ok {
			row[k] = historyTime(v)
		}
	}
	for _, k := range []string{"veracity", "capture_confidence"} {
		if n, ok := number(f[k]); ok {
			row[k] = apix.Float(n)
		}
	}
}

// The memories route uses a non-strict document budget. A missing
// snapshot costs a scan row only, while a hit consumes a document.
func (s *Product) lineageTarget(tx docstore.TenantReadTx, w *listWalk, id string) (productRow, bool, error) {
	if w.deadline.Sub(s.Clock.Now()) <= 50*time.Millisecond {
		w.remaining = -1
		return nil, false, nil
	}
	var raw productRow
	exists, err := tx.Get([]string{"memory_items", id}, &raw)
	if exists {
		w.documents--
		if !s.Clock.Now().Before(w.deadline) {
			w.remaining = -1
		}
	}
	return raw, exists, err
}
