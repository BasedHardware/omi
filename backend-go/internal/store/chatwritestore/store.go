// Package chatwritestore implements chat mutations on an owner-bound transaction.
// The caller supplies docstore.Fenced for each transaction, including each delete page.
package chatwritestore

import (
	"errors"
	"maps"
	"path"
	"time"
)

// Fields is one Firestore document.
type Fields = map[string]any

// Row keeps the physical document ID separate from the public message ID.
type Row struct {
	ID   string
	Data Fields
}

// Tx is a single owner's users/{uid} transaction. Empty collection and ID
// address the owner root. Scan uses equality filters and optionally newest first.
type Tx interface {
	Get(collection, id string) (Fields, bool, error)
	Scan(collection string, equal Fields, newest bool, limit int) ([]Row, error)
	Set(collection, id string, data Fields) error
	Delete(collection, id string) error
}

// Fence runs a retryable transaction. No external effects belong in the callback.
type Fence func(func(Tx) error) error

const sessions = "chat_sessions"

func str(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

func number(v any) int64 {
	n, ok := v.(int64)
	if !ok {
		return 0
	}
	return n
}

func sessionID(m Fields) string {
	if id := str(m["chat_session_id"]); id != "" {
		return id
	}
	return str(m["session_id"])
}

func current(tx Tx, app any) (Row, error) {
	for _, ordered := range []bool{true, false} {
		rows, err := tx.Scan(sessions, Fields{"plugin_id": app}, ordered, 1)
		if err != nil {
			return Row{}, err
		}
		if len(rows) > 0 {
			return rows[0], nil
		}
	}
	return Row{}, nil
}

// Target resolves an explicit session only within the authenticated owner.
func Target(f Fence, id string, app any) (string, any, bool, error) {
	var row Row
	err := f(func(tx Tx) error {
		if id == "" {
			var err error
			row, err = current(tx, app)
			return err
		}
		data, ok, err := tx.Get(sessions, id)
		if ok {
			row = Row{id, data}
		} else {
			row = Row{}
		}
		return err
	})
	if id != "" {
		app = str(row.Data["app_id"])
		if app == "" {
			app = str(row.Data["plugin_id"])
		}
		if app == "" || app == "null" {
			app = nil
		}
	}
	return row.ID, app, id == "" || row.ID != "", err
}

// Session creates once, or patches only an existing document. Never expose private context.
func Session(f Fence, id string, patch Fields, create bool, now time.Time) (Fields, bool, error) {
	var result Fields
	err := f(func(tx Tx) error {
		result = nil
		data, exists, err := tx.Get(sessions, id)
		if err != nil || (!exists && !create) {
			return err
		}
		if !exists {
			data = Fields{"id": id, "created_at": now, "title": "New Chat", "preview": nil, "message_count": 0, "starred": false}
		}
		if !exists || !create {
			maps.Copy(data, patch)
			data["updated_at"] = now
			if err := tx.Set(sessions, id, data); err != nil {
				return err
			}
		}
		result = sessionView(id, data, now)
		return nil
	})
	return result, result != nil, err
}

func sessionView(id string, data Fields, now time.Time) Fields {
	out := Fields{"id": id, "title": "New Chat", "message_count": 0, "starred": false, "preview": nil, "channel": nil, "channel_link_id": nil, "surface": nil}
	for k := range out {
		if data[k] != nil && k != "id" {
			out[k] = data[k]
		}
	}
	if out["title"] == "" {
		out["title"] = "New Chat"
	}
	app := data["app_id"]
	if app == nil {
		app = data["plugin_id"]
	}
	out["app_id"], out["plugin_id"] = app, app
	created, updated := data["created_at"], data["updated_at"]
	if created == nil {
		created = updated
	}
	if created == nil {
		created = now
	}
	if updated == nil {
		updated = created
	}
	out["created_at"], out["updated_at"] = created, updated
	return out
}

func message(tx Tx, id string) (Row, error) {
	rows, err := tx.Scan("messages", Fields{"id": id}, false, 1)
	if err != nil || len(rows) == 0 {
		return Row{}, err
	}
	return rows[0], nil
}

// Missing checks all referenced public IDs before a share can be published.
func Missing(f Fence, ids []string) (int, error) {
	missing := -1
	err := f(func(tx Tx) error {
		missing = -1
		for i, id := range ids {
			row, err := message(tx, id)
			if err != nil {
				return err
			}
			if row.ID == "" {
				missing = i
				break
			}
		}
		return nil
	})
	return missing, err
}

// Report returns the Python refusal detail or an empty string on success.
func Report(f Fence, id string) (string, error) {
	var detail string
	err := f(func(tx Tx) error {
		row, err := message(tx, id)
		if err != nil {
			return err
		}
		switch {
		case row.ID == "":
			detail = "Message not found"
		case row.Data["sender"] != "ai":
			detail = "Only AI messages can be reported"
		case row.Data["reported"] == true:
			detail = "Message already reported"
		default:
			detail = ""
			if err := invalidate(tx, []Row{row}); err != nil {
				return err
			}
			row.Data["reported"] = true
			return tx.Set("messages", row.ID, row.Data)
		}
		return nil
	})
	return detail, err
}

func invalidate(tx Tx, rows []Row) error {
	root, exists, err := tx.Get("", "")
	if err != nil {
		return err
	}
	if !exists {
		return errors.New("chat: missing owner")
	}
	dirty := map[string]Fields{}
	for _, row := range rows {
		id := sessionID(row.Data)
		if id == "" || dirty[id] != nil {
			continue
		}
		data, ok, err := tx.Get(sessions, id)
		if err != nil {
			return err
		}
		if ok {
			delete(data, "shaped_context")
			data["shaped_context_revision"] = number(data["shaped_context_revision"]) + 1
			dirty[id] = data
		}
	}
	for id, data := range dirty {
		if err := tx.Set(sessions, id, data); err != nil {
			return err
		}
	}
	root["chat_context_generation"] = number(root["chat_context_generation"]) + 1
	return tx.Set("", "", root)
}

// Delete removes messages in bounded pages. Cascade deletes a named session
// across apps. Clear filters by plugin_id and keeps explicit sessions.
func Delete(f Fence, id string, app any, cascade bool) (int, error) {
	total := 0
	for {
		count := 0
		err := f(func(tx Tx) error {
			var err error
			count, err = removeBatch(tx, id, app, cascade)
			return err
		})
		if err != nil {
			return total, err
		}
		total += count
		if count < 200 {
			return total, nil
		}
	}
}

func deletePage(tx Tx, rows []Row, id string, cascade bool) error {
	if len(rows) > 0 && !cascade {
		if err := invalidate(tx, rows); err != nil {
			return err
		}
	}
	for _, row := range rows {
		if err := tx.Delete("messages", row.ID); err != nil {
			return err
		}
	}
	if cascade && len(rows) < 200 {
		return tx.Delete(sessions, id)
	}
	return nil
}

// DocumentID extracts the last segment from a docstore.ScanRow path.
func DocumentID(p string) string { return path.Base(p) }

func removeBatch(tx Tx, id string, app any, cascade bool) (int, error) {

	if cascade {
		if id == "" {
			return 0, errors.New("chat: missing session id")
		}
		if _, ok, err := tx.Get(sessions, id); err != nil || !ok {
			return 0, err
		}
	} else if _, ok, err := tx.Get("", ""); err != nil {
		return 0, err
	} else if !ok {
		return 0, errors.New("chat: missing owner")
	}
	filters := Fields{}
	if !cascade {
		filters["plugin_id"] = app
	}
	if id != "" {
		filters["chat_session_id"] = id
	}
	rows, err := tx.Scan("messages", filters, false, 200)
	if err != nil {
		return 0, err
	}
	return len(rows), deletePage(tx, rows, id, cascade)
}
