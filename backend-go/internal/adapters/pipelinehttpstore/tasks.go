package pipelinehttpstore

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"maps"
	"path"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func linked(tx *docstore.Tx, parent docstore.Ref, id string) (bool, error) {
	scan := docstore.GroupScan{Collection: "action_items", Fields: []string{"deleted"}, Filters: []docstore.Filter{{Field: "conversation_id", Operator: "==", Value: id}}, Limit: 100}
	for {
		docs, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return false, err
		}
		for _, doc := range docs {
			if doc.Fields["deleted"] != true {
				return true, nil
			}
		}
		if len(docs) < scan.Limit {
			return false, nil
		}
		scan.AfterPath = docs[len(docs)-1].Path
	}
}

// linkedBatch marks each id in batch (at most 30) that has a live action item, paging the
// `in` query by document name until every id is found, as linked_task_presence does in
// backend/database/conversation_task_links.py. Firestore bills one read per page at least.
func linkedBatch(tx *docstore.Tx, parent docstore.Ref, batch []string, out map[string]bool) error {
	scan := docstore.GroupScan{Collection: "action_items", Fields: []string{"conversation_id", "deleted"}, Filters: []docstore.Filter{{Field: "conversation_id", Operator: "in", Value: batch}}, Limit: 100}
	for slices.ContainsFunc(batch, func(id string) bool { return !out[id] }) {
		docs, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return err
		}
		for _, doc := range docs {
			if id := text(doc.Fields["conversation_id"]); slices.Contains(batch, id) && doc.Fields["deleted"] != true {
				out[id] = true
			}
		}
		if len(docs) < scan.Limit {
			return nil
		}
		scan.AfterPath = docs[len(docs)-1].Path
	}
	return nil
}

// visibleParents marks every id absent and returns, sorted, the ids whose conversation
// exists and is neither deleted nor locked.
func visibleParents(tx *docstore.Tx, uid string, ids []string, out map[string]bool) ([]string, error) {
	var visible []string
	for _, id := range ids {
		out[id] = false
		ref, err := docstore.Doc("users", uid, "conversations", id)
		if err != nil {
			return nil, err
		}
		var data row
		ok, err := tx.Get(ref, &data)
		if err != nil {
			return nil, err
		}
		if ok && data["deleted"] != true && data["is_locked"] != true && !playback.Quarantined(data) {
			visible = append(visible, id)
		}
	}
	slices.Sort(visible)
	return visible, nil
}

// presenceCall is one Presence request's cache state: the entry it pinned, and whether
// the answer came from it.
type presenceCall struct {
	visible   []string
	key       string
	version   int64
	versioned bool
	cached    bool
}

// Presence reads parent visibility, then linked action items for the visible parents in
// sorted batches of 30, in one snapshot. The linked answer comes from Python's 15-second
// cache entry when one exists, and a computed answer is stored there (presence_cache.go).
func (s Store) Presence(ctx context.Context, c apix.Call, ids []string) (map[string]bool, error) {
	uid := c.Tenant()
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	out := map[string]bool{}
	var call presenceCall
	err = s.DB.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		call = presenceCall{}
		visible, e := visibleParents(tx, uid, ids, out)
		if e != nil || len(visible) == 0 {
			return e
		}
		call.visible = visible
		if call.version, call.versioned = s.presenceVersion(ctx, uid); call.versioned {
			call.key = presenceKey(uid, call.version, visible)
			var hit map[string]bool
			if hit, call.cached = s.cachedPresence(ctx, call.key, visible); call.cached {
				maps.Copy(out, hit)
				return nil
			}
		}
		for batch := range slices.Chunk(visible, 30) {
			if e := linkedBatch(tx, root, batch, out); e != nil {
				return e
			}
		}
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		err = errors.Join(err, pipelinehttp.ErrDeleting)
	}
	if err == nil && call.versioned && !call.cached {
		s.storePresence(ctx, uid, call.version, call.key, call.visible, out)
	}
	return out, err
}

type page = pipelinehttp.Page

func (s Store) sign(domain string, b []byte) []byte {
	mac := hmac.New(sha256.New, s.CursorKey)
	mac.Write(append([]byte(domain+":"), b...))
	return mac.Sum(nil)
}

func (s Store) encode(domain string, m row) (string, error) {
	b, err := json.Marshal(m)
	if err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(append(s.sign(domain, b), b...)), nil
}

func (s Store) decode(domain, scope, raw string) (row, error) {
	buf, err := base64.RawURLEncoding.DecodeString(raw)
	if err != nil || len(buf) <= 32 || !hmac.Equal(buf[:32], s.sign(domain, buf[32:])) {
		return nil, pipelinehttp.ErrCursor
	}
	var m row
	if json.Unmarshal(buf[32:], &m) != nil || m["scope"] != scope || m["v"] != float64(1) {
		return nil, pipelinehttp.ErrCursor
	}
	if age := seconds(s.Clock.Now()) - number(m["issued"]); age < -60 || age > 3600 {
		return nil, pipelinehttp.ErrCursor
	}
	return m, nil
}

const (
	taskDomain = "conversation-task-filter-v1"
	listDomain = "conversation-list-cursor-v1"
)

func (s Store) cursor(scope string, doc docstore.ScanRow) (string, error) {
	issued := s.Clock.Now().Unix()
	inner, err := s.encode(listDomain, row{"scope": scope, "v": 1, "issued": issued, "ts": doc.Fields["created_at"], "id": path.Base(doc.Path)})
	if err != nil {
		return "", err
	}
	return s.encode(taskDomain, row{"scope": scope, "v": 1, "issued": issued, "position": row{"after": inner}})
}

func (s Store) scan(uid, scope, cursor string) (docstore.GroupScan, error) {
	q := docstore.GroupScan{Collection: "conversations", Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true, Limit: 101,
		Fields: strings.Fields("created_at started_at finished_at status structured.title structured.overview structured.category starred folder_id visibility source language discarded deleted is_locked user_title dream_duplicate_of sync_bridge_pending sync_merged_into pre_pairing_quarantined home_hidden_reason")}
	if cursor == "" {
		return q, nil
	}
	m, err := s.decode(taskDomain, scope, cursor)
	if err != nil {
		return q, err
	}
	pos := as[row](m["position"])
	next, err := s.decode(listDomain, scope, text(pos["after"]))
	if err != nil {
		return q, err
	}
	stamp, err := time.Parse(time.RFC3339Nano, text(next["ts"]))
	id := text(next["id"])
	if err != nil || id == "" || strings.Contains(id, "/") || id == "." || id == ".." {
		return q, pipelinehttp.ErrCursor
	}
	q.After = []any{stamp}
	q.AfterPath = "users/" + uid + "/conversations/" + id
	return q, nil
}

func visible(m row, q page) bool {
	if playback.Quarantined(m) || m["deleted"] == true || m["is_locked"] == true || m["sync_bridge_pending"] == true || text(m["dream_duplicate_of"]) != "" || text(m["sync_merged_into"]) != "" {
		return false
	}
	if m["status"] != "completed" && m["status"] != "processing" || !q.Discarded && m["discarded"] == true {
		return false
	}
	if q.Folder != nil && *q.Folder != "" && m["folder_id"] != *q.Folder || q.Starred != nil && (m["starred"] == true) != *q.Starred {
		return false
	}
	stamp := as[time.Time](m["created_at"])
	return !stamp.Before(q.Start) && (q.End.IsZero() || !stamp.After(q.End))
}

func project(doc docstore.ScanRow, q page) row {
	m := doc.Fields
	if !visible(m, q) {
		return nil
	}
	structured, ok := m["structured"].(row)
	if !ok {
		structured = row{}
		m["structured"] = structured
	}
	if v, ok := m["user_title"].(string); ok {
		structured["title"] = v
	}
	query := strings.ToLower(strings.TrimSpace(q.Query))
	if !strings.Contains(strings.ToLower(text(structured["title"])+" "+text(structured["overview"])), query) {
		return nil
	}
	for _, k := range []string{"user_title", "deleted", "dream_duplicate_of", "sync_bridge_pending", "sync_merged_into", "pre_pairing_quarantined", "home_hidden_reason"} {
		delete(m, k)
	}
	m["id"] = path.Base(doc.Path)
	m["revision"] = doc.UpdateTime
	return m
}

// Page intersects visible conversation candidates with live task links.
func (s Store) Page(ctx context.Context, c apix.Call, q page) (pipelinehttp.Object, error) {
	if len(s.CursorKey) == 0 {
		return nil, errors.New("missing cursor signer")
	}
	uid := c.Tenant()
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	scope, err := pageScope(uid, q)
	if err != nil {
		return nil, err
	}
	scan, err := s.scan(uid, scope, q.Cursor)
	if err != nil {
		return nil, err
	}
	var out row
	err = s.DB.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		docs, e := tx.ScanChildren(root, scan)
		if e != nil {
			return e
		}
		out, e = s.filter(tx, root, q, scope, docs)
		return e
	})
	return out, err
}

func pageScope(uid string, q page) (string, error) {
	date := func(t time.Time) any {
		if t.IsZero() {
			return nil
		}
		return strings.Replace(iso(t), "T", " ", 1)
	}
	m := row{"uid": uid, "task-filter-v1": row{"query": q.Query, "starred": q.Starred, "folder_id": q.Folder, "start_date": date(q.Start), "end_date": date(q.End), "include_discarded": q.Discarded, "limit": q.Limit}}
	raw, err := canonical(m)
	if err != nil {
		return "", err
	}
	// Python query_scope uses the default comma-space and colon-space separators.
	var b strings.Builder
	quoted, escaped := false, false
	for _, r := range raw {
		b.WriteRune(r)
		if !quoted && (r == ',' || r == ':') {
			b.WriteByte(' ')
		}
		if !escaped && r == '"' {
			quoted = !quoted
		}
		escaped = !escaped && r == '\\'
	}
	return digest(b.String()), nil
}

func (s Store) filter(tx *docstore.Tx, root docstore.Ref, q page, scope string, docs []docstore.ScanRow) (row, error) {
	var e error
	items := []row{}
	out := row{"partial": false, "next_cursor": nil}
	for i, doc := range docs {
		if item := project(doc, q); item != nil {
			found, readErr := linked(tx, root, path.Base(doc.Path))
			if readErr != nil {
				return nil, readErr
			}
			if found {
				items = append(items, item)
			}
		}
		if len(items) == q.Limit || i == 99 {
			if i < len(docs)-1 {
				out["partial"] = len(items) < q.Limit
				out["next_cursor"], e = s.cursor(scope, doc)
				if e != nil {
					return nil, e
				}
			}
			break
		}
	}
	out["items"] = items
	return out, nil
}
