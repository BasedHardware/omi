package memorystore

import (
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// A projection can omit evidence. Check the stored references, including ones
// hidden from provenance, before counting this memory toward a page or limit.
type mcpProjection struct {
	source sourceRow
	item   productRow
	refs   []string
}

// memoryRead belongs to one tenant snapshot, including all its source windows.
type memoryRead struct {
	budget  int
	deleted docstore.DeletedSet
}

func newMemoryRead() memoryRead {
	return memoryRead{budget: 5000, deleted: docstore.DeletedSet{}}
}

func (read *memoryRead) charge(n int) error {
	if n > read.budget {
		return mcpoauth.ReadError(503, "Memory read budget exhausted. Narrow the query.")
	}
	read.budget -= n
	return nil
}

func (read *memoryRead) visible(tx docstore.TenantReadTx, rows []mcpProjection) ([]mcpProjection, error) {
	pending := map[string]bool{}
	for i := range rows {
		rows[i].refs = append(rows[i].refs, memoryConversations(rows[i].source.raw)...)
		for _, id := range rows[i].refs {
			if _, checked := read.deleted[id]; !checked && docstore.StorableID(id) {
				pending[id] = true
			}
		}
	}
	if err := read.charge(len(pending)); err != nil {
		return nil, err
	}
	deleted, err := tx.DeletedConversations(slices.Collect(maps.Keys(pending)))
	if err != nil {
		return nil, errors.Join(mcpoauth.ReadError(503, "Memory privacy checks unavailable."), err)
	}
	maps.Copy(read.deleted, deleted)
	return slices.DeleteFunc(rows, func(row mcpProjection) bool {
		for _, id := range row.refs {
			if gone, checked := read.deleted[id]; !checked || gone {
				return true
			}
		}
		return false
	}), nil
}

// Mirror conversation_sources.memory_conversation_ids on the stored document.
func memoryConversations(raw fields) []string {
	var ids []string
	add := func(value any) {
		if value == nil { // Explicitly detached.
			return
		}
		id, ok := value.(string)
		if !ok || strings.TrimSpace(id) != id {
			id = "" // An uncheckable reference must not look detached.
		}
		ids = append(ids, id)
	}
	addEvidence := func(e fields) {
		add(e["conversation_id"])
		if e["source_type"] == "conversation" {
			add(e["source_id"])
		}
	}
	add(raw["source_conversation_id"])
	addMemoryLinks(raw, add)
	for _, item := range []fields{raw, raw.object("candidate")} {
		addEvidence(item)
		for _, key := range []string{"evidence", "evidence_set"} {
			entries := item[key]
			if envelope, ok := entries.(productRow); ok {
				addEvidence(envelope)
				entries = envelope["references"]
			}
			eachMemoryObject(entries, addEvidence)
		}
	}
	return ids
}

func eachMemoryObject(value any, visit func(fields)) {
	if list, ok := value.([]any); ok {
		for _, v := range list {
			if obj, ok := v.(productRow); ok {
				visit(obj)
			}
		}
	}
}

func addMemoryLinks(raw fields, add func(any)) {
	eachMemoryObject(raw["provenance"], func(p fields) {
		if p["kind"] == "conversation" {
			add(p["id"])
		}
	})
	eachMemoryObject(raw["memories"], func(m fields) { add(m["id"]) })
	if ids, ok := raw["memories_id"].([]any); ok {
		for _, id := range ids {
			add(id)
		}
	}
	block := func(b fields) {
		switch b["type"] {
		case "itemLink":
			if b["kind"] == "conversation" {
				add(b["id"])
			}
		case "captureLink", "conversationLink":
			add(b["conversation_id"])
		}
	}
	eachMemoryObject(raw["content_blocks"], block)
	meta := raw.object("metadata")
	if text := strings.TrimSpace(raw.text("metadata")); strings.HasPrefix(text, "{") {
		if err := json.Unmarshal([]byte(text), &meta); err != nil {
			return
		}
	}
	eachMemoryObject(meta["content_blocks"], block)
}

// Older copies used memory_id for the conversation. Encrypted evidence
// contributes references only. Never copy it into the response projection.
func historicalLinks(uid string, row sourceRow, codec *crypt.Codec) ([]string, bool) {
	var ids []string
	if key := row.raw["memory_id"]; key != nil && key != row.point.ID {
		id, ok := key.(string)
		if !ok || !docstore.StorableID(id) || strings.TrimSpace(id) != id {
			return nil, false
		}
		ids = append(ids, id)
	}
	switch evidence := row.raw["evidence"].(type) {
	case nil, []any:
		// Plain evidence is checked by memoryConversations on the stored row.
	case string:
		if row.raw["data_protection_level"] != "enhanced" {
			return nil, false
		}
		data, err := codec.Open(uid, evidence)
		var entries []any
		if err != nil || json.Unmarshal(data, &entries) != nil || entries == nil {
			return nil, false
		}
		ids = append(ids, memoryConversations(fields{"evidence": entries})...)
	default:
		return nil, false
	}
	return ids, true
}
