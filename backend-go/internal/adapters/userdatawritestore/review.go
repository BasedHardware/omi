package userdatawritestore

import (
	"maps"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/userdatawrite"
)

func conflict() error {
	return userdatawrite.Refusal(409, "Knowledge ledger history cannot be restored")
}

func standalone(d doc) bool {
	labels, valid := d["sensitivity_labels"].([]any)
	return d["status"] == "superseded" && d["intent_backed"] == true && d["valid_to"] != nil && str(d["superseded_by"]) == "" && str(d["canonical_memory_id"]) == "" && d["source_state"] == "active" && d["processing_state"] == "processed" && valid && len(labels) == 0 && object(d["promotion"])["user_review"] != false
}

func (m *mutation) tail(d doc) (doc, error) {
	if standalone(d) {
		return d, nil
	}
	selected := d
	seen := map[string]bool{}
	for d["status"] == "superseded" {
		next := str(d["superseded_by"])
		if next == "" || seen[next] || len(seen) >= 100 || d["valid_to"] == nil {
			return nil, conflict()
		}
		seen[next] = true
		row, err := m.load(next)
		if err != nil {
			return nil, err
		}
		if row["ledger_schema_version"] != ledger || row["kind"] != "fact" || str(row["slot"]) != str(selected["slot"]) || str(row["subject_entity_id"]) != str(selected["subject_entity_id"]) {
			return nil, conflict()
		}
		d = row
	}
	if d["status"] != "active" || d["valid_to"] != nil || str(d["superseded_by"]) != "" {
		return nil, conflict()
	}
	return d, nil
}

func (m *mutation) appendFact(c command, d doc) (doc, error) {
	if d["ledger_schema_version"] != ledger || d["kind"] != "fact" {
		return nil, conflict()
	}
	content := strings.TrimSpace(c.Value)
	if c.Op == "revert" {
		if d["status"] != "superseded" {
			return nil, conflict()
		}
		content = str(d["content"])
	}
	if strings.TrimSpace(content) == "" {
		return nil, userdatawrite.Refusal(422, "Memory correction must not be blank")
	}
	id := stable(strings.Join([]string{m.uid, c.Op, c.ID, c.Value}, "|"))
	tail, err := m.tail(d)
	if err != nil {
		return nil, err
	}
	if tail["memory_id"] == id {
		return doc{"status": "ok", "memory": publicMemory(tail)}, nil
	}
	if c.Op == "edit" && d["status"] != "active" {
		return nil, conflict()
	}
	existing, err := m.get(items, id)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, conflict()
	}
	fresh := maps.Clone(d)
	fresh["status"], fresh["memory_id"], fresh["content"] = "active", id, content
	fresh["valid_from"], fresh["captured_at"], fresh["visibility"] = m.now, m.now, tail["visibility"]
	fresh["valid_to"], fresh["superseded_by"], fresh["item_revision"] = nil, nil, int64(0)
	fresh["supersedes"] = tail["memory_id"]
	if !standalone(tail) {
		tail["valid_to"] = m.now
	}
	tail["status"], tail["superseded_by"] = "superseded", id
	if err = m.persist(str(tail["memory_id"]), tail, false); err != nil {
		return nil, err
	}
	if err = m.persist(id, fresh, true); err != nil {
		return nil, err
	}
	return doc{"status": "ok", "memory": publicMemory(fresh)}, nil
}

func decision(c command, row doc) string {
	if c.Value != "timeout" {
		return c.Value
	}
	value, ok := c.Fields["current_veracity"].(float64)
	if !ok {
		if fallback, valid := row["veracity"].(float64); valid {
			value = fallback
		}
	}
	if value >= 0.75 {
		return "accept"
	}
	return "drop"
}

func validSource(row, d doc, id, uid string) bool {
	return d["uid"] == uid && d["memory_id"] == id && d["status"] == "active" && object(d["promotion"])["route"] == "review" &&
		str(d["ledger_commit_id"]) != "" && str(d["content_hash"]) != "" && str(d["ledger_commit_id"]) == str(row["source_commit_id"]) && number(d["item_revision"]) > 0 && number(d["item_revision"]) == number(row["source_item_revision"]) &&
		str(d["content_hash"]) == str(row["source_content_hash"])
}

func (m *mutation) resolve(c command) (doc, error) {
	const queue = "memory_review_queue"
	row, err := m.get(queue, c.ID)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, userdatawrite.Refusal(404, "Review item not found")
	}
	id := str(row["fact_id"])
	if row["status"] != "pending" && row["status"] != "pending_review" {
		return doc{"status": "already_resolved", "item": row, "commit": nil, "correction": nil}, nil
	}
	if correction, ok := c.Fields["correction"].(doc); ok && !validCorrection(row, correction) {
		return nil, userdatawrite.Refusal(400, "Invalid review correction")
	}
	action := decision(c, row)
	if row["authority"] == "canonical_memory" {
		d, readErr := m.get(items, id)
		if readErr != nil {
			return nil, readErr
		}
		if !validSource(row, d, id, m.uid) {
			return doc{"status": "stale_review", "commit": nil, "correction": nil}, nil
		}
		if err = m.resolveSource(action, id, d, c.Fields); err != nil {
			return nil, err
		}
	} else if id != "" {
		m.change.IDs = append(m.change.IDs, id)
	}
	status := map[string]string{"accept": "accepted", "correct": "accepted", "reject": "rejected", "drop": "dropped"}[action]
	row["decision"], row["status"], row["resolved_at"], row["updated_at"] = action, status, m.now, m.now
	row["reason"] = str(c.Fields["reason"])
	row["candidate"], row["permitted_uses"] = doc{"id": id}, []string{}
	if err = m.save(queue, c.ID, row, false); err != nil {
		return nil, err
	}
	return doc{"status": "resolved", "decision": action, "item": row, "correction": nil, "commit": nil}, nil
}

func (m *mutation) resolveSource(action, id string, d, fields doc) error {
	if action == "reject" || action == "drop" {
		return m.tombstone(id)
	}
	p := object(d["promotion"])
	p["route"], p["reviewed"], p["user_review"] = "accepted", true, true
	d["promotion"] = p
	if action == "correct" {
		correction := object(fields["correction"])
		if target := str(correction["target_fact_id"]); target != "" && target != id {
			other, err := m.load(target)
			if err != nil {
				return err
			}
			if other["status"] != "active" {
				return missing()
			}
			id, d = target, other
		}
		args := object(d["arguments"])
		maps.Copy(args, object(correction["arg_changes"]))
		d["arguments"] = args
		if v := str(correction["content"]); v != "" {
			d["content"] = v
		}
	}
	return m.persist(id, d, false)
}
