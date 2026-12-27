package reviewstore

import (
	"cmp"
	"fmt"
	"maps"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (a *page) factIDs(p *projection) ([]string, error) {
	ids := map[string]bool{}
	remaining := 20
	for _, key := range a.identities {
		for _, source := range []struct{ collection, date string }{{"memories", "created_at"}, {"memory_items", "captured_at"}} {
			if remaining == 0 {
				break
			}
			rows, err := p.pageRows(docstore.GroupScan{Collection: source.collection, Fields: []string{"subject_entity_id"}, Filters: []docstore.Filter{{Field: "subject_entity_id", Operator: "==", Value: key}}, Orders: []docstore.ScanOrder{{Field: source.date, Descending: true}}, Limit: remaining})
			if err != nil {
				return nil, err
			}
			remaining -= len(rows)
			for _, r := range rows {
				ids[path.Base(r.Path)] = true
			}
		}
	}
	return slices.Sorted(maps.Keys(ids)), nil
}

func historicalFact(s *Store, p *projection, uid, id string) (map[string]any, error) {
	receipt := fmt.Sprintf("receipt_%x", s.codec.Sign([]byte("memory-privacy-receipt.v2\n"+uid+"\n"+id)))
	row, err := p.get("memory_deletion_receipts", receipt)
	if err != nil || row["schema_version"] == "memory_deletion_receipt.v2" && row["uid"] == uid && row["receipt_id"] == receipt {
		return nil, err
	}
	override, err := p.get("memory_historical_overrides", id)
	if err != nil {
		return nil, err
	}
	if override != nil {
		switch cmp.Or(text(override["status"]), text(override["suppression"])) {
		case "hidden", "tombstoned", "superseded", "active":
			return map[string]any{}, nil
		default:
			return nil, entityError(503, "Canonical memory unavailable")
		}
	}
	row, err = p.get("memories", id)
	if err != nil || text(row["id"]) == "" || hiddenFact(row) {
		return nil, err
	}
	if v, ok := row["visibility"]; ok && v != "private" && v != "public" && v != "shared" {
		return map[string]any{}, nil
	}
	if _, ok := row["content"].(string); !ok {
		return map[string]any{}, nil
	}
	return row, nil
}

func hiddenFact(m map[string]any) bool {
	return m["hidden"] == true || m["suppressed"] == true || m["pre_pairing_quarantined"] == true || m["home_hidden_reason"] == "pre_account_untrusted_capture" || m["is_locked"] == true || m["user_review"] == false
}

func (s *Store) canonicalFact(uid, id string, raw map[string]any) (map[string]any, error) {
	promotion := asObject(raw["promotion"])
	if raw["uid"] != uid || raw["memory_id"] != id {
		return nil, entityError(503, "Canonical memory unavailable")
	}
	version, ok := numericGeneration(raw["version"])
	created, valid := raw["captured_at"].(time.Time)
	updated, dated := raw["updated_at"].(time.Time)
	if !ok || version < 1 || !valid || !dated || updated.Before(created) || raw["status"] == "active" && strings.TrimSpace(text(raw["content"])) == "" {
		return nil, entityError(503, "Canonical memory unavailable")
	}
	if !validCanonical(raw) {
		return nil, entityError(503, "Canonical memory unavailable")
	}
	memory, err := factEvidence(raw, created)
	if err != nil {
		return nil, err
	}
	if raw["tier"] == "archive" {
		if s.hideUndecided || promotion["route"] != "review" {
			return map[string]any{}, nil
		}
	}
	return eligibleFact(raw, memory, promotion)
}

func eligibleFact(raw, memory, promotion map[string]any) (map[string]any, error) {
	if raw["status"] != "active" || raw["processing_state"] != "processed" || hiddenFact(promotion) || truthy(promotion["is_locked"]) || promotion["chat_deleted"] == true {
		return map[string]any{}, nil
	}
	if raw["source_state"] != "active" && raw["source_state"] != "missing" {
		return map[string]any{}, nil
	}
	if v := raw["visibility"]; v != "public" && v != "private" && v != "shared" {
		return map[string]any{}, nil
	}
	labels, ok := raw["sensitivity_labels"].([]any)
	if !ok {
		return nil, entityError(503, "Canonical memory unavailable")
	}
	for _, label := range labels {
		switch strings.ToLower(strings.TrimSpace(text(label))) {
		case "credential", "secret", "financial", "health", "intimate", "minor", "minors", "workplace_confidential", "identity_authentication":
			return map[string]any{}, nil
		}
	}
	return memory, nil
}

func factEvidence(raw map[string]any, created time.Time) (map[string]any, error) {
	memory := map[string]any{"subject_entity_id": raw["subject_entity_id"], "content": raw["content"], "manually_added": raw["user_asserted"], "created_at": created}
	evidence := []any{}
	active := false
	for _, v := range list(raw["evidence"]) {
		e := asObject(v)
		if e["source_state"] == nil || e["source_state"] == "active" {
			active = true
		}
		if !validEvidence(e) {
			return nil, entityError(503, "Canonical memory unavailable")
		}
		evidence = append(evidence, map[string]any{"source_type": e["source_type"], "source_id": e["source_id"]})
		if e["source_type"] == "conversation" && truthy(e["source_id"]) {
			memory["conversation_id"] = e["source_id"]
		}
	}
	if raw["user_asserted"] != true && raw["source_state"] == "active" && !active {
		return nil, entityError(503, "Canonical memory unavailable")
	}
	memory["evidence"] = evidence
	return memory, nil
}

func factSources(row map[string]any) []string {
	sources := []string{}
	add := func(raw any) {
		if truthy(raw) {
			sources = append(sources, text(raw))
		}
	}
	add(row["conversation_id"])
	add(row["source_conversation_id"])
	for _, v := range list(row["evidence"]) {
		entry := asObject(v)
		add(entry["conversation_id"])
		if entry["source_type"] == "conversation" {
			add(entry["source_id"])
		}
	}
	return sources
}

func (a *page) facts(s *Store, p *projection) error {
	ids, err := a.factIDs(p)
	if err != nil || len(ids) == 0 {
		return err
	}
	if len(ids) > p.remaining {
		return ErrEntityBudget
	}
	p.remaining -= len(ids)
	docs, err := p.tx.GetMany("memory_items", ids)
	if err != nil {
		return err
	}
	linked := map[string]map[string]any{}
	var sources []string
	for i, id := range ids {
		var row map[string]any
		if docs[i].Exists {
			row, err = s.canonicalFact(a.uid, id, docs[i].Fields)
		} else {
			row, err = historicalFact(s, p, a.uid, id)
		}
		if err != nil {
			return err
		}
		if len(row) == 0 || !slices.Contains(a.identities, text(row["subject_entity_id"])) {
			continue
		}
		refs := factSources(row)
		if slices.ContainsFunc(refs, func(key string) bool { return !docstore.StorableID(key) || a.withheld[key] }) {
			continue
		}
		linked[id] = row
		sources = append(sources, refs...)
	}
	return a.visibleFacts(s, p, ids, linked, sources)
}

func (a *page) visibleFacts(s *Store, p *projection, ids []string, linked map[string]map[string]any, sources []string) error {
	removed, err := p.removed(sources)
	if err != nil {
		return err
	}
	conversations := map[string]bool{}
	for id, row := range linked {
		if slices.ContainsFunc(factSources(row), func(key string) bool { return removed[key] }) {
			delete(linked, id)
			continue
		}
		if cid := text(row["conversation_id"]); cid != "" {
			conversations[cid] = true
		}
	}
	if err = a.hydrate(s, p, conversations); err != nil {
		return err
	}
	a.formatFacts(ids, linked)
	return nil
}

func (a *page) formatFacts(ids []string, linked map[string]map[string]any) {
	facts, decisions := []any{}, []any{}
	for _, id := range ids {
		row := linked[id]
		if row == nil {
			continue
		}
		source := a.factSource(row)
		if source == nil {
			continue
		}
		fact := map[string]any{"fact_id": id, "text": row["content"], "source": source}
		facts = append(facts, fact)
		if a.target.Type == "project" && (row["predicate"] == "decision" || row["category"] == "decision") {
			decisions = append(decisions, fact)
		}
	}
	a.body["facts"], a.body["decisions"] = facts, decisions
}

func (a *page) factSource(row map[string]any) map[string]any {
	at, ok := wireDate(row["created_at"], false)
	if !ok {
		return nil
	}
	if id := text(row["conversation_id"]); id != "" {
		conv := a.cache[id]
		if conv == nil {
			return nil
		}
		a.recent[id] = true
		if start, valid := wireDate(conv["started_at"], false); valid {
			at = start
		}
		label := conversationTitle(conv)
		if a.hides != nil && a.hides(conv) {
			label = ""
		}
		return map[string]any{"kind": "conversation", "label": label, "conversation_id": id, "at": at}
	}
	var origin string
	if entries := list(row["evidence"]); len(entries) > 0 {
		origin = text(asObject(entries[0])["source_type"])
	}
	kind, label := "chat", "Chat"
	if row["manually_added"] == true || strings.HasPrefix(origin, "explicit_user") {
		kind, label = "user", "You"
	} else if strings.Contains(origin, "screen") {
		kind, label = "screen", "Screen"
	}
	return map[string]any{"kind": kind, "label": label, "conversation_id": nil, "at": at}
}
