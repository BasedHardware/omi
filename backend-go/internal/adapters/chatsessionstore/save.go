package chatsessionstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func optionalStringValue(v *string) any {
	if v == nil {
		return nil
	}
	return *v
}

func fingerprint(r chatsessions.SaveRequest) (string, error) {
	fields := map[string]any{"app_id": r.App, "message_source": r.Source, "metadata": r.Metadata, "sender": r.Sender, "session_id": r.Session, "text": r.Text}
	if r.Blocks != nil {
		fields["content_blocks"] = r.Blocks
	}
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(fields); err != nil {
		return "", err
	}
	return fmt.Sprintf("sha256:%x", sha256.Sum256(bytes.TrimSuffix(buf.Bytes(), []byte{'\n'}))), nil
}

func isoformat(t time.Time) string {
	if t.Nanosecond()/1000 == 0 {
		return t.UTC().Format("2006-01-02T15:04:05-07:00")
	}
	return t.UTC().Format("2006-01-02T15:04:05.000000-07:00")
}

// Save arbitrates a client revision before touching the session preview or count.
func (s *Store) Save(ctx context.Context, call apix.Call, r chatsessions.SaveRequest) (chatsessions.Saved, error) {
	now := s.now()
	var id string
	if r.ClientID != nil {
		id = *r.ClientID
	} else {
		id = s.id()
	}
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, messages, id)
	if err != nil {
		return chatsessions.Saved{}, storageError(err)
	}
	hash, err := fingerprint(r)
	if err != nil {
		return chatsessions.Saved{}, storageError(err)
	}
	for _, block := range r.Blocks {
		if _, convertErr := storedBlockValue(block); convertErr != nil {
			return chatsessions.Saved{}, storageError(convertErr)
		}
	}
	session, err := s.saveSession(ctx, call, id, r)
	if err != nil {
		return chatsessions.Saved{}, storageError(err)
	}
	var out chatsessions.Saved
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var old map[string]any
		if r.ClientID != nil {
			exists, readErr := tx.Get(ref, &old)
			if readErr != nil {
				return readErr
			}
			if exists {
				var revisionErr error
				out, revisionErr = revise(tx, owner, ref, old, r, hash, now)
				return revisionErr
			}
		}
		out = chatsessions.Saved{ID: id, CreatedAt: isoformat(now), Session: session, Created: true, Revision: r.Revision}
		return persist(tx, owner, ref, session, r, id, hash, now)
	})
	s.metrics.record(r, owner, now, err)
	if err == nil && r.Sender == "human" {
		s.noteChat(ctx, owner, now)
	}
	return out, storageError(err)
}

func (s *Store) saveSession(ctx context.Context, call apix.Call, id string, r chatsessions.SaveRequest) (string, error) {
	if r.Session != nil && *r.Session != "" {
		return *r.Session, nil
	}
	var target chatsessions.MessageScope
	var retry bool
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		if r.ClientID != nil {
			var existing map[string]any
			found, readErr := tx.Get([]string{messages, id}, &existing)
			if readErr != nil {
				return readErr
			}
			if found {
				retry = true
				target.SessionID = textOr(existing["chat_session_id"], textOr(existing["session_id"], ""))
				return nil
			}
		}
		var scopeErr error
		target, scopeErr = mobileScope(tx, chatsessions.MessageScope{AppID: r.App})
		return scopeErr
	})
	if err != nil || retry || target.SessionID != "" {
		return target.SessionID, err
	}
	created, err := s.Create(ctx, call, chatsessions.CreateSession{AppID: r.App})
	return created.ID, err
}

func persist(tx *docstore.Tx, owner string, ref docstore.Ref, session string, r chatsessions.SaveRequest, id, hash string, now time.Time) error {
	header, err := sessionRef(owner, session)
	if err != nil {
		return err
	}
	var fields map[string]any
	found, err := tx.Get(header, &fields)
	if err != nil {
		return err
	}
	row := map[string]any{"id": id, "text": r.Text, "created_at": now, "sender": r.Sender, "type": "text", "app_id": r.App, "plugin_id": r.App, "session_id": session, "chat_session_id": session, "from_external_integration": false, "rating": nil, "reported": false, "memories_id": []string{}, "metadata": r.Metadata, "message_source": r.Source}
	if r.Blocks != nil {
		row["content_blocks"] = r.Blocks
	}
	if r.ClientID != nil {
		row["client_message_id"] = id
		row["client_message_payload_hash"] = hash
		if r.Revision != nil {
			row["journal_revision"] = *r.Revision
		}
	}
	if err = tx.Create(ref, row); err != nil || !found {
		return err
	}
	return tx.Update(header, map[string]any{"updated_at": now, "message_count": integer(fields["message_count"]) + 1, "preview": preview(r.Text)})
}

func matchesAliases(row map[string]any, first, second string, want any) bool {
	a, hasA := row[first]
	b, hasB := row[second]
	return (hasA || hasB || want == nil) && (!hasA || a == want) && (!hasB || b == want)
}

func samePayload(row map[string]any, r chatsessions.SaveRequest, hash string) bool {
	if stored := row["client_message_payload_hash"]; stored != nil {
		return stored == hash
	}
	if row["text"] != r.Text || row["metadata"] != optionalStringValue(r.Metadata) {
		return false
	}
	if r.Blocks == nil {
		return true
	}
	a, errA := json.Marshal(r.Blocks)
	b, errB := json.Marshal(row["content_blocks"])
	return errA == nil && errB == nil && bytes.Equal(a, b)
}

func revise(tx *docstore.Tx, owner string, ref docstore.Ref, row map[string]any, r chatsessions.SaveRequest, hash string, now time.Time) (chatsessions.Saved, error) {
	conflict := &apix.Error{Status: 409, Reason: apix.ReasonInvalidRequest, Detail: "client_message_id payload conflict"}
	source, ok := row["message_source"]
	if !ok {
		source = "desktop_chat"
	}
	if row["sender"] != r.Sender || source != r.Source || !matchesAliases(row, "app_id", "plugin_id", optionalStringValue(r.App)) ||
		(r.Session != nil && !matchesAliases(row, "chat_session_id", "session_id", *r.Session)) {
		return chatsessions.Saved{}, conflict
	}
	stored := max(integer(row["journal_revision"]), 1)
	if (r.Revision == nil || *r.Revision == stored) && !samePayload(row, r, hash) {
		return chatsessions.Saved{}, conflict
	}
	session := textOr(row["chat_session_id"], textOr(row["session_id"], ""))
	updated := r.Revision != nil && *r.Revision > stored
	if updated {
		patch := map[string]any{"text": r.Text, "metadata": r.Metadata, "client_message_payload_hash": hash, "journal_revision": *r.Revision}
		if r.Blocks != nil {
			patch["content_blocks"] = r.Blocks
		}
		if err := commitRevision(tx, owner, ref, session, patch); err != nil {
			return chatsessions.Saved{}, err
		}
		maps.Copy(row, patch)
	}
	created := textOr(row["created_at"], isoformat(now))
	if t, valid := row["created_at"].(time.Time); valid {
		created = isoformat(t)
	}
	out := chatsessions.Saved{ID: *r.ClientID, CreatedAt: created, Updated: updated, Revision: row["journal_revision"]}
	if session != "" {
		out.Session = session
	}
	return out, nil
}

func commitRevision(tx *docstore.Tx, owner string, ref docstore.Ref, session string, patch map[string]any) error {
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	var user map[string]any
	if _, err = tx.Get(parent, &user); err != nil {
		return err
	}
	if session != "" {
		if err = invalidateSession(tx, owner, session); err != nil {
			return err
		}
	}
	if err = tx.Update(ref, patch); err != nil {
		return err
	}
	return tx.Update(parent, map[string]any{"chat_context_generation": integer(user["chat_context_generation"]) + 1})
}

func (s *Store) noteChat(ctx context.Context, owner string, now time.Time) {
	s.activityMu.Lock()
	day := now.UTC().Format(time.DateOnly)
	if day != s.activityDay {
		s.activityDay = day
		s.order = nil
		s.seen = map[string]bool{}
	}
	if s.seen[owner] {
		s.activityMu.Unlock()
		return
	}
	if len(s.seen) >= 100000 {
		delete(s.seen, s.order[0])
		s.order = s.order[1:]
	}
	s.seen[owner] = true
	s.order = append(s.order, owner)
	s.activityMu.Unlock()
	if _, err := s.results.Do(ctx, "SET", "users:"+owner+":active:chat", "1", "EX", "1209600"); err != nil {
		return
	}
	if _, err := s.results.Do(ctx, "SET", "feature_activity:markers_since", strconv.FormatInt(now.Unix(), 10), "NX"); err != nil {
		return
	}
}

// Firestore encodes json.Number as a string. Keep the JSON integer/double distinction.
func storedBlockValue(value any) (any, error) {
	switch item := value.(type) {
	case json.Number:
		if n, err := item.Int64(); err == nil {
			return n, nil
		}
		return item.Float64()
	case map[string]any:
		for k, v := range item {
			converted, err := storedBlockValue(v)
			if err != nil {
				return nil, err
			}
			item[k] = converted
		}
	case []any:
		for i, v := range item {
			converted, err := storedBlockValue(v)
			if err != nil {
				return nil, err
			}
			item[i] = converted
		}
	}
	return value, nil
}
