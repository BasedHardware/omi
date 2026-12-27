package chatsessionstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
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
		for _, block := range r.Blocks {
			if _, err := blockNumbers(block, true); err != nil {
				return "", err
			}
		}
		fields["content_blocks"] = r.Blocks
	}
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(fields); err != nil {
		return "", err
	}
	// encoding/json always escapes line and paragraph separators. Preserve
	// escaped backslashes in literal sequences while restoring those runes.
	raw := bytes.TrimSuffix(buf.Bytes(), []byte{'\n'})
	var canonical bytes.Buffer
	for i := 0; i < len(raw); i++ {
		if raw[i] == '\\' && i+1 < len(raw) {
			if bytes.HasPrefix(raw[i:], []byte("\\u2028")) || bytes.HasPrefix(raw[i:], []byte("\\u2029")) {
				canonical.WriteRune('\u2028' + rune(raw[i+5]-'8'))
				i += 5
				continue
			}
			canonical.WriteByte(raw[i])
			i++
		}
		canonical.WriteByte(raw[i])
	}
	return fmt.Sprintf("sha256:%x", sha256.Sum256(canonical.Bytes())), nil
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
		if _, convertErr := blockNumbers(block, false); convertErr != nil {
			return chatsessions.Saved{}, storageError(convertErr)
		}
	}
	cacheKey := "user:" + owner + ":data_protection_level"
	cached, _, cacheErr := s.results.Get(ctx, cacheKey)
	if cacheErr != nil {
		cached = ""
	}
	out, old, publish, err := s.saveFenced(ctx, call, r, ref, id, hash, cached, now)
	s.metrics.record(r, owner, now, err)
	// Python fills the level cache before validating the session reference.
	if publish != "" && (err == nil || errors.Is(err, errSaveInput)) {
		s.cacheLevel(ctx, cacheKey, publish)
	}
	if err != nil {
		return chatsessions.Saved{}, storageError(err)
	}
	if r.Sender == "human" {
		s.noteChat(ctx, owner, now)
	}
	if !out.Created {
		return revisionResponse(out, old, r.Revision, now)
	}
	return out, nil
}

func (s *Store) saveFenced(ctx context.Context, call apix.Call, r chatsessions.SaveRequest, ref docstore.Ref, id, hash, cached string, now time.Time) (chatsessions.Saved, map[string]any, string, error) {
	owner := call.Tenant()
	var publish string
	var out chatsessions.Saved
	var old map[string]any
	err := s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		old, publish = nil, ""
		if r.ClientID != nil {
			exists, e := tx.Get(ref, &old)
			if e != nil {
				return e
			}
			if exists {
				updated, revisionErr := s.revise(tx, owner, ref, old, r, hash)
				out = chatsessions.Saved{ID: id, Updated: updated}
				return revisionErr
			}
		}
		level := cached
		if level == "" {
			var readErr error
			level, readErr = profileLevel(tx, owner)
			if readErr != nil {
				return readErr
			}
			publish = level
		}
		var createErr error
		out, createErr = s.createMessage(tx, owner, ref, r, id, hash, level, now)
		return createErr
	})
	return out, old, publish, err
}

func profileLevel(tx *docstore.Tx, owner string) (string, error) {
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return "", err
	}
	var user map[string]any
	if _, err = tx.Get(parent, &user); err != nil {
		return "", err
	}
	return textOr(user["data_protection_level"], "enhanced"), nil
}

func (s *Store) cacheLevel(ctx context.Context, key, value string) {
	if _, err := s.results.Do(ctx, "SET", key, value, "NX"); err != nil {
		return
	}
}

func (s *Store) createMessage(tx *docstore.Tx, owner string, ref docstore.Ref, r chatsessions.SaveRequest, id, hash, level string, now time.Time) (chatsessions.Saved, error) {
	text, err := s.sealChat(owner, r.Text, level)
	if err != nil {
		return chatsessions.Saved{}, err
	}
	line, err := s.sealChat(owner, preview(r.Text), level)
	if err != nil {
		return chatsessions.Saved{}, err
	}
	session, err := s.saveSession(tx, owner, r, line, level, now)
	if err != nil {
		return chatsessions.Saved{}, err
	}
	out := chatsessions.Saved{ID: id, CreatedAt: isoformat(now), Session: &session, Created: true, Revision: r.Revision}
	return out, tx.Create(ref, savedFields(r, id, session, hash, text, level, now))
}

func (s *Store) sealChat(owner, text, level string) (string, error) {
	if level != "enhanced" {
		return text, nil
	}
	if s.codec == nil {
		return "", gatedHistory()
	}
	return s.codec.Seal(owner, []byte(text))
}

// Acquire inside the same transaction as the client ID check. A retry must
// never create an empty session or increment the preview count twice.
func (s *Store) saveSession(tx *docstore.Tx, owner string, r chatsessions.SaveRequest, line, level string, now time.Time) (string, error) {
	var id string
	var fields map[string]any
	if r.Session != nil && *r.Session != "" {
		id = *r.Session
		ref, err := sessionRef(owner, id)
		if err != nil {
			return "", errSaveInput
		}
		exists, err := tx.Get(ref, &fields)
		if err != nil || !exists {
			return id, err
		}
	} else {
		rows, err := currentSessions(tx, owner, r.App)
		if err != nil {
			return "", err
		}
		if len(rows) != 0 {
			id, fields = rowID(rows[0]), rows[0].Fields
		}
	}
	create := id == ""
	if create {
		id = s.id()
	}
	header, err := sessionRef(owner, id)
	if err != nil {
		return "", err
	}
	updates := map[string]any{"updated_at": now, "message_count": increment(fields["message_count"]), "preview": line}
	if level == "enhanced" {
		updates["preview"], updates[protectedPreview] = nil, line
	} else if !create {
		updates[protectedPreview] = docstore.DeleteField
	}
	if !create {
		return id, tx.Update(header, updates)
	}
	app := optionalStringValue(r.App)
	updates["id"], updates["title"], updates["created_at"] = id, defaultTitle, now
	updates["app_id"], updates["plugin_id"], updates["starred"] = app, app, false
	return id, tx.Create(header, updates)
}

func currentSessions(tx *docstore.Tx, owner string, app *string) ([]docstore.ScanRow, error) {
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	scan := docstore.GroupScan{
		Collection: sessions, Filters: []docstore.Filter{equal("plugin_id", optionalStringValue(app))},
		Fields: []string{"created_at", "message_count"}, Limit: 1,
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
	}
	rows, err := tx.ScanChildren(parent, scan)
	if err != nil || len(rows) > 0 {
		return rows, err
	}
	scan.Orders = nil
	scan.DocumentIDDescending = false
	return tx.ScanChildren(parent, scan)
}

var errSaveInput = saveFailure()

func saveFailure() error {
	return &apix.Error{Status: 500, Reason: chatsessions.StoreFailed, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func savedFields(r chatsessions.SaveRequest, id, session, hash, text, level string, now time.Time) map[string]any {
	row := map[string]any{
		"id": id, "text": text, "data_protection_level": level, "created_at": now,
		"sender": r.Sender, "type": "text", "app_id": r.App, "plugin_id": r.App,
		"session_id": session, "chat_session_id": session, "from_external_integration": false,
		"rating": nil, "reported": false, "memories_id": []string{}, "metadata": r.Metadata, "message_source": r.Source,
	}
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
	return row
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

func (s *Store) revise(tx *docstore.Tx, owner string, ref docstore.Ref, row map[string]any, r chatsessions.SaveRequest, hash string) (bool, error) {
	conflict := &apix.Error{Status: 409, Reason: apix.ReasonInvalidRequest, Detail: "client_message_id payload conflict"}
	source, ok := row["message_source"]
	if !ok {
		source = "desktop_chat"
	}
	if row["sender"] != r.Sender || source != r.Source || !matchesAliases(row, "app_id", "plugin_id", optionalStringValue(r.App)) ||
		(r.Session != nil && !matchesAliases(row, "chat_session_id", "session_id", *r.Session)) {
		return false, conflict
	}
	if row["data_protection_level"] == "enhanced" && row["client_message_payload_hash"] == nil {
		if text, e := s.messageText(owner, textOr(row["text"], ""), "enhanced"); e == nil {
			row["text"] = text
		}
	}
	stored, err := storedRevision(row["journal_revision"])
	if err != nil {
		return false, err
	}
	if stored == 0 {
		stored = 1
	}
	if (r.Revision == nil || *r.Revision == stored) && !samePayload(row, r, hash) {
		return false, conflict
	}
	if r.Revision == nil || *r.Revision <= stored {
		return false, nil
	}
	session := textOr(row["chat_session_id"], textOr(row["session_id"], ""))
	patch := map[string]any{"text": r.Text, "metadata": r.Metadata, "client_message_payload_hash": hash, "journal_revision": *r.Revision}
	if r.Blocks != nil {
		patch["content_blocks"] = r.Blocks
	}
	return true, s.commitRevision(tx, owner, ref, session, patch)
}

func storedRevision(raw any) (int64, error) {
	switch v := raw.(type) {
	case nil:
		return 0, nil
	case int64:
		return v, nil
	case float64:
		return int64(v), nil
	case bool:
		if v {
			return 1, nil
		}
		return 0, nil
	case string:
		if v == "" {
			return 0, nil
		}
		n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
		if err == nil {
			return n, nil
		}
	}
	return 0, saveFailure()
}

// FastAPI validates the response after the commit and product event.
func revisionResponse(out chatsessions.Saved, row map[string]any, revision *int64, now time.Time) (chatsessions.Saved, error) {
	switch v := row["created_at"].(type) {
	case time.Time:
		out.CreatedAt = isoformat(v)
	case string, nil:
		out.CreatedAt = textOr(v, isoformat(now))
	default:
		return out, saveFailure()
	}
	session := row["chat_session_id"]
	if session == nil || session == "" {
		session = row["session_id"]
	}
	if session != nil {
		out.Session = optionalText(session)
		if out.Session == nil {
			return out, saveFailure()
		}
	}
	if out.Updated {
		out.Revision = revision
	} else if v := row["journal_revision"]; v != nil {
		n, err := storedRevision(v)
		if err != nil || v == "" {
			return out, saveFailure()
		}
		if f, ok := v.(float64); ok && f != float64(n) {
			return out, saveFailure()
		}
		out.Revision = &n
	}
	return out, nil
}

func (s *Store) commitRevision(tx *docstore.Tx, owner string, ref docstore.Ref, session string, patch map[string]any) error {
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	var user map[string]any
	if exists, e := tx.Get(parent, &user); e != nil {
		return e
	} else if !exists {
		return saveFailure()
	}
	level := textOr(user["data_protection_level"], "enhanced")
	text, err := s.sealChat(owner, textOr(patch["text"], ""), level)
	if err != nil {
		return err
	}
	patch["text"], patch["data_protection_level"] = text, level
	if session != "" {
		if err = invalidateSession(tx, owner, session); err != nil {
			return err
		}
	}
	if err = tx.Update(ref, patch); err != nil {
		return err
	}
	return tx.Update(parent, map[string]any{"chat_context_generation": increment(user["chat_context_generation"])})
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

// The fingerprint uses Python number spellings. Firestore then needs
// native numeric values because the SDK stores json.Number as a string.
func blockNumbers(value any, canonical bool) (any, error) {
	switch item := value.(type) {
	case json.Number:
		if canonical {
			return json.Number(pyNumber(item)), nil
		}
		if n, err := item.Int64(); err == nil {
			return n, nil
		}
		return item.Float64()
	case map[string]any:
		for k, v := range item {
			converted, err := blockNumbers(v, canonical)
			if err != nil {
				return nil, err
			}
			item[k] = converted
		}
	case []any:
		for i, v := range item {
			converted, err := blockNumbers(v, canonical)
			if err != nil {
				return nil, err
			}
			item[i] = converted
		}
	}
	return value, nil
}
