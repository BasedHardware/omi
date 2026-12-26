// Package chatreadstore implements chat reads within a fenced tenant snapshot.
package chatreadstore

import (
	"encoding/json"
	"strings"
)

// Row is a stored document. No Firestore paths leave the snapshot.
type Row = map[string]any

// Query selects one equality and optionally orders by creation time and
// document key descending. Next resumes after the last row including ties.
type Query struct {
	Collection, Field string
	Value             any
	Newest            bool
	Limit             int
}

// Page contains one bounded result from ScanChildren.
type Page struct {
	Rows []Row
	Next func(limit int) (Page, error)
}

// Snapshot is bound to TenantReadTx.Get and ScanChildren inside ReadTenant.
// Neither the snapshot nor a page continuation may escape the callback.
type Snapshot struct {
	Get  func([]string, any) (bool, error)
	Scan func(Query) (Page, error)
}

// History returns found=false only for an explicit session that doesn't exist.
func (s Snapshot) History(app, session string, limit, offset int) ([]Row, bool, error) {
	if session != "" {
		if !segment(session) {
			return nil, false, nil
		}
		var doc Row
		found, err := s.Get([]string{"chat_sessions", session}, &doc)
		if err != nil || !found {
			return nil, false, err
		}
	} else {
		current, err := s.current(app)
		if err != nil {
			return nil, false, err
		}
		session = current
	}
	q := Query{Collection: "messages", Field: "plugin_id", Value: plugin(app), Newest: true}
	if session != "" {
		q.Field, q.Value = "chat_session_id", session
	}
	rows, err := s.visible(q, limit, offset)
	if err != nil {
		return nil, false, err
	}
	if err := s.dropDeleted(rows); err != nil {
		return nil, false, err
	}
	for _, pair := range [][2]string{{"memories", "conversations"}, {"files", "files"}} {
		if err := s.attach(rows, pair[0], pair[1]); err != nil {
			return nil, false, err
		}
	}
	return rows, true, nil
}

func segment(id string) bool {
	return id != "" && id != "." && id != ".." && !strings.Contains(id, "/")
}

func plugin(app string) any {
	if app == "" {
		return nil
	}
	return app
}

func (s Snapshot) current(app string) (string, error) {
	q := Query{Collection: "chat_sessions", Field: "plugin_id", Value: plugin(app), Newest: true, Limit: 1}
	page, err := s.Scan(q)
	if err == nil && len(page.Rows) == 0 {
		q.Newest = false
		page, err = s.Scan(q)
	}
	if err != nil || len(page.Rows) == 0 {
		return "", err
	}
	id := optional[string](page.Rows[0]["id"])
	return id, nil
}

func (s Snapshot) visible(q Query, limit, offset int) ([]Row, error) {
	out := make([]Row, 0, limit)
	// Unsigned arithmetic keeps even a MaxInt offset from wrapping.
	budget := uint(offset) + uint(limit) + 1000
	q.Limit = int(min(100, budget-1000))
	page, err := s.Scan(q)
	hidden := false
	for err == nil {
		for _, row := range page.Rows {
			if automatic(row) {
				hidden = true
				continue
			}
			budget--
			switch {
			case row["reported"] == true:
				hidden = true
			case offset > 0:
				offset--
			default:
				out = append(out, row)
			}
			if len(out) == limit || budget == 0 {
				return out, nil
			}
		}
		if len(page.Rows) < q.Limit {
			return out, nil
		}
		q.Limit = int(min(100, budget))
		if !hidden {
			q.Limit = int(min(100, budget-1000))
		}
		page, err = page.Next(q.Limit)
	}
	return nil, err
}

// dropDeleted takes out the links to conversations the owner has deleted, as Python's
// filter_chat_sources does. The message stays. A marker that cannot be read fails the page.
func (s Snapshot) dropDeleted(rows []Row) error {
	known := map[string]bool{}
	for _, row := range rows {
		ids := optional[[]any](row["memories_id"])
		kept := make([]any, 0, len(ids))
		for _, id := range ids {
			gone, err := s.deleted(known, id)
			if err != nil {
				return err
			}
			if !gone {
				kept = append(kept, id)
			}
		}
		if len(kept) != len(ids) {
			row["memories_id"] = kept
		}
	}
	return nil
}

func (s Snapshot) deleted(known map[string]bool, raw any) (bool, error) {
	id, ok := raw.(string)
	if !ok || !segment(id) {
		return false, nil
	}
	gone, seen := known[id]
	if seen {
		return gone, nil
	}
	gone, err := s.Get([]string{"deleted_conversations", id}, &struct{}{})
	known[id] = gone
	return gone, err
}

func (s Snapshot) attach(rows []Row, key, collection string) error {
	cache := map[string]Row{}
	for _, row := range rows {
		ids := optional[[]any](row[key+"_id"])
		linked := make([]any, 0, len(ids))
		for _, raw := range ids {
			id, ok := raw.(string)
			if !ok || !segment(id) {
				continue
			}
			if err := s.load(cache, collection, id); err != nil {
				return err
			}
			if doc := cache[id]; doc != nil {
				linked = append(linked, doc)
			}
		}
		row[key] = linked
	}
	return nil
}

// Shared resolves stored ids, not document keys. Preserve token order and
// duplicates. A share lookup has no history visibility predicate.
func (s Snapshot) Shared(ids []string) ([]Row, error) {
	rows := make([]Row, 0, len(ids))
	for _, id := range ids {
		page, err := s.Scan(Query{Collection: "messages", Field: "id", Value: id, Limit: 1})
		if err != nil {
			return nil, err
		}
		rows = append(rows, page.Rows...)
	}
	return rows, nil
}

// Share is the payload at chat_share:{token}.
type Share struct {
	UID  string   `json:"uid"`
	Name string   `json:"display_name"`
	IDs  []string `json:"message_ids"`
}

// ParseShare treats missing or unreadable Redis entries as expired links.
func ParseShare(value string) (Share, bool) {
	var share Share
	err := json.Unmarshal([]byte(value), &share)
	return share, err == nil && segment(share.UID) && share.IDs != nil
}

func truth(v any) bool {
	switch x := v.(type) {
	case []any:
		return len(x) > 0
	case Row:
		return len(x) > 0
	default:
		return v != nil && v != false && v != "" && v != float64(0) && v != int64(0)
	}
}

func automatic(row Row) bool {
	meta := optional[Row](row["metadata"])
	if raw, ok := row["metadata"].(string); ok {
		if json.Unmarshal([]byte(raw), &meta) != nil {
			meta = nil
		}
	}
	key := optional[string](meta["continuityKey"])
	if truth(meta["chatFirstIntentId"]) || truth(meta["chatFirstIntentSource"]) ||
		meta["origin"] == "proactive_notification" || row["message_source"] == "proactive_notification" ||
		(row["sender"] == "ai" && strings.HasPrefix(key, "notification:")) {
		return true
	}
	switch row["type"] {
	case "task", "goal", "question", "day_summary":
		return true
	}
	raw, ok := row["content_blocks"]
	if !ok {
		raw = meta["content_blocks"]
	}
	blocks := optional[[]any](raw)
	for _, block := range blocks {
		b := optional[Row](block)
		if truth(b["coldStartSequence"]) || truth(b["cold_start_sequence"]) {
			return true
		}
	}
	return false
}

func optional[T any](v any) T {
	if value, ok := v.(T); ok {
		return value
	}
	var zero T
	return zero
}

func (s Snapshot) load(cache map[string]Row, collection, id string) error {
	if _, seen := cache[id]; !seen {
		var doc Row
		found, err := s.Get([]string{collection, id}, &doc)
		if err != nil {
			return err
		}
		cache[id] = nil
		if found && doc["id"] == id {
			cache[id] = doc
		}
	}
	return nil
}

// MCPMessages reads the main app's visible history without selecting a
// current session or joining attachments and conversation references.
func (s Snapshot) MCPMessages(limit, offset int) ([]Row, error) {
	return s.visible(Query{Collection: "messages", Field: "plugin_id", Newest: true}, limit, offset)
}
