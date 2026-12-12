package userdatawritestore

import (
	"crypto/sha256"
	"fmt"
	"maps"
	"path"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/userdatawrite"
)

const items = "memory_items"
const ledger = "knowledge_ledger.v1"

func str(v any) string {
	if x, valid := v.(string); valid {
		return x
	}
	return ""
}
func number(v any) int64 {
	if x, valid := v.(int64); valid {
		return x
	}
	return 0
}
func object(v any) doc {
	x, valid := v.(doc)
	if !valid || x == nil {
		return doc{}
	}
	return x
}
func ok() doc { return doc{"status": "ok"} }
func marker(s string) string {
	return strings.Join(strings.Fields(strings.ReplaceAll(strings.ToLower(s), "-", "_")), "_")
}

func perFile(v any) bool {
	tags, valid := v.([]any)
	if !valid {
		return false
	}
	seen := map[string]bool{}
	for _, tag := range tags {
		seen[marker(str(tag))] = true
	}
	return seen["local_files"] && seen["onboarding"] && (seen["projects"] || seen["documents"] || seen["downloads"] || seen["recent_file"])
}

func publicMemory(d doc) doc {
	p := object(d["promotion"])
	out := doc{"id": d["memory_id"], "uid": d["uid"], "created_at": d["captured_at"], "manually_added": d["user_asserted"] == true, "memory_tier": d["tier"]}
	for key := range strings.FieldsSeq("content visibility updated_at ledger_schema_version kind predicate arguments subject_entity_id evidence valid_from valid_to") {
		if d[key] != nil {
			out[key] = d[key]
		}
	}
	for key := range strings.FieldsSeq("reviewed is_baseline is_read is_locked is_dismissed") {
		out[key] = p[key] == true
	}
	for key := range strings.FieldsSeq("category tags user_review") {
		out[key] = p[key]
	}
	return out
}

func (m *mutation) create(c command) (doc, error) {
	result := []doc{}
	for i, in := range c.Items {
		id := stable(fmt.Sprintf("%s|%d|%d", m.seed, m.now.UnixNano(), i))
		manual := in["category"] == "manual"
		source := "api"
		if manual {
			source = "manual"
		}
		d := doc{"uid": m.uid, "memory_id": id, "content": in["content"], "visibility": in["visibility"], "user_asserted": manual,
			"captured_at": m.now, "updated_at": m.now, "status": "active", "source_state": "active", "processing_state": "pending", "tier": "long_term", "version": 1, "sensitivity_labels": []string{},
			"evidence":  []doc{{"source_type": source, "source_id": id, "source_state": "active"}},
			"promotion": doc{"category": in["category"], "tags": in["tags"], "manually_added": manual}}
		for key := range strings.FieldsSeq("predicate arguments subject_entity_id object_entity_ids qualifiers subject_scope valid_to") {
			if in[key] != nil {
				d[key] = in[key]
			}
		}
		if !perFile(in["tags"]) {
			if err := m.persist(id, d, true); err != nil {
				return nil, err
			}
			if in["visibility"] == "public" {
				m.change.Public = true
			}
		} else if c.Op != "single" {
			continue
		}
		result = append(result, publicMemory(d))
	}
	if c.Op == "single" && len(result) == 1 {
		return result[0], nil
	}
	return doc{"created_count": len(result), "memories": result}, nil
}

func (m *mutation) persist(id string, d doc, create bool) error {
	d["item_revision"] = number(d["item_revision"]) + 1
	d["updated_at"] = m.now
	d["content_hash"] = fmt.Sprintf("%x", sha256.Sum256([]byte(str(d["content"]))))
	m.change.IDs = append(m.change.IDs, id)
	return m.save(items, id, d, create)
}

func missing() error { return userdatawrite.Refusal(404, "Memory not found") }

func (m *mutation) load(id string) (doc, error) {
	d, err := m.get(items, id)
	if err != nil {
		return nil, err
	}
	if d == nil || d["status"] == "tombstoned" || d["deleted"] == true || d["memory_id"] != id || d["uid"] != m.uid {
		return nil, missing()
	}
	if d["is_locked"] == true || object(d["promotion"])["is_locked"] == true {
		return nil, userdatawrite.Refusal(402, "A paid plan is required to access this memory.")
	}
	return d, nil
}

func (m *mutation) modify(c command) (doc, error) {
	d, err := m.load(c.ID)
	if err != nil {
		return nil, err
	}
	if c.Op == "revert" || c.Op == "edit" && d["ledger_schema_version"] == ledger {
		return m.appendFact(c, d)
	}
	if d["status"] != "active" {
		return nil, missing()
	}
	switch c.Op {
	case "visibility":
		d["visibility"] = c.Value
		m.change.Public = c.Value == "public"
	case "edit":
		d["content"] = c.Value
	default:
		p := object(d["promotion"])
		maps.Copy(p, c.Fields)
		d["promotion"] = p
	}
	if err = m.persist(c.ID, d, false); err != nil {
		return nil, err
	}
	if c.Op == "read" {
		return publicMemory(d), nil
	}
	return ok(), nil
}

func (m *mutation) tombstone(id string) error {
	m.change.IDs = append(m.change.IDs, id)
	return m.save(items, id, doc{"uid": m.uid, "memory_id": id, "status": "tombstoned", "updated_at": m.now}, false)
}

func (m *mutation) remove(c command) (doc, error) {
	ids := c.IDs
	if c.Op == "delete" {
		ids = []string{c.ID}
	}
	if c.Op == "clear" {
		rows, err := m.scan(items)
		if err != nil {
			return nil, err
		}
		for _, r := range rows {
			if r.Fields["status"] == "tombstoned" || c.Value == "default" && r.Fields["tier"] == "archive" {
				continue
			}
			ids = append(ids, path.Base(r.Path))
		}
	} else {
		for _, id := range ids {
			if _, err := m.load(id); err != nil {
				return nil, err
			}
		}
	}
	for _, id := range ids {
		if err := m.tombstone(id); err != nil {
			return nil, err
		}
	}
	return ok(), nil
}
