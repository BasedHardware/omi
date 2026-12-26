package chatsessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const owner = "uid-test-chat"
const other = "uid-test-other"
const sessionID = "00112233-4455-4677-8899-aabbccddeeff"

func fixture(t *testing.T, codec *crypt.Codec) (docstoretest.Bench, *Store, apix.Call, time.Time) {
	t.Helper()
	b := docstoretest.Open(t)
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	store := New(b.Store, clock.Fixed{T: now}, func() string { return sessionID }, codec)
	return b, store, apitest.CallForTest(t, owner), now
}

func put(t *testing.T, b docstoretest.Bench, tenant, path string, value map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc("users/"+tenant+path).Set(t.Context(), value); err != nil {
		t.Fatal(err)
	}
}

func get(t *testing.T, b docstoretest.Bench, path string) map[string]any {
	t.Helper()
	row, err := b.Raw.Doc("users/" + owner + path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return row.Data()
}

func request(t *testing.T, handler http.Handler, method, path, body string, expected int) []byte {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+apitest.TestAdminKey+owner)
	r := httptest.NewRecorder()
	handler.ServeHTTP(r, req)
	if r.Code != expected {
		t.Fatalf("%s %s = %d, want %d, body %s", method, path, r.Code, expected, r.Body)
	}
	return r.Body.Bytes()
}

type emulatorGate struct{ store *docstore.Store }

func (g emulatorGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	row, err := g.store.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: row != nil, Status: row["wipe_status"]}, err
}

func TestSessionRoutesUseOwnerAndLegacyShape(t *testing.T) {
	t.Parallel()
	b, store, _, now := fixture(t, nil)
	kit := apitest.Open(t, chatsessions.Unit(store, store), apitest.Deps{
		Gate: emulatorGate{b.Store}, Limiter: apitest.Unlimited{}, Clock: clock.Fixed{T: now},
	})
	handler := kit.Handler()
	const root = "/v2/chat-sessions"
	created := request(t, handler, http.MethodPost, root, `{"title":"","app_id":"app"}`, http.StatusOK)
	var value chatsessions.Session
	if err := json.Unmarshal(created, &value); err != nil {
		t.Fatal(err)
	}
	if value.ID != sessionID || value.Title != "New Chat" || value.PluginID == nil || *value.PluginID != "app" {
		t.Fatalf("created = %s", created)
	}
	stored := get(t, b, "/chat_sessions/"+sessionID)
	if stored["plugin_id"] != "app" || stored["app_id"] != "app" || stored["message_count"] != int64(0) {
		t.Fatalf("stored = %v", stored)
	}
	put(t, b, owner, "/chat_sessions/legacy", map[string]any{"plugin_id": "app", "updated_at": now.Add(-time.Hour)})
	put(t, b, other, "/chat_sessions/foreign", map[string]any{"plugin_id": "app", "updated_at": now})
	body := request(t, handler, http.MethodGet, root+"?app_id=app&offset=1&limit=1", "", http.StatusOK)
	var list []chatsessions.Session
	if err := json.Unmarshal(body, &list); err != nil {
		t.Fatal(err)
	}
	if len(list) != 1 || list[0].ID != "legacy" || list[0].Title != "New Chat" ||
		list[0].AppID == nil || *list[0].AppID != "app" || !list[0].CreatedAt.Equal(now.Add(-time.Hour)) {
		t.Fatalf("legacy list = %s", body)
	}
	request(t, handler, http.MethodGet, root+"/foreign", "", http.StatusNotFound)
	request(t, handler, http.MethodPatch, root+"/legacy", `{"title":"Renamed","starred":true}`, http.StatusOK)
	body = request(t, handler, http.MethodGet, root+"?app_id=app&starred=true", "", http.StatusOK)
	if err := json.Unmarshal(body, &list); err != nil {
		t.Fatal(err)
	}
	if len(list) != 1 || list[0].Title != "Renamed" || !list[0].Starred {
		t.Fatalf("starred list = %s", body)
	}
}

func message(id string, when time.Time, overrides map[string]any) map[string]any {
	row := map[string]any{"id": id, "created_at": when, "text": id, "sender": "human", "type": "text",
		"plugin_id": nil, "chat_session_id": "s1"}
	maps.Copy(row, overrides)
	return row
}

func TestMessageAliasValidation(t *testing.T) {
	t.Parallel()
	store := &Store{}
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	for _, fields := range []map[string]any{
		{"app_id": int64(7), "plugin_id": "legacy"},
		{"app_id": nil, "plugin_id": int64(7)},
	} {
		if _, err := store.projectMessage(owner, message("m", now, fields)); !errors.Is(err, errMalformedMessage) {
			t.Fatalf("invalid app alias %v returned %v", fields, err)
		}
	}
}

func TestHistoryOffsetReconcileAndCount(t *testing.T) {
	t.Parallel()
	b, store, call, now := fixture(t, nil)
	for _, seed := range []struct {
		id     string
		fields map[string]any
	}{
		{"g", map[string]any{"chat_session_id": "other"}},
		{"f", map[string]any{"reported": true}},
		{"e", map[string]any{"metadata": `{"chatFirstIntentId":"auto"}`}},
		{"d", map[string]any{"sender": "malformed"}},
		{"c", map[string]any{"plugin_id": "app", "metadata": `{"content_blocks":[{"type":"text"}]}`}},
		{"b", nil}, {"a", nil},
	} {
		put(t, b, owner, "/messages/"+seed.id, message(seed.id, now, seed.fields))
	}
	put(t, b, other, "/messages/theirs", message("theirs", now, nil))
	scope := chatsessions.MessageScope{SessionID: "s1"}
	list, err := store.Messages(t.Context(), call, chatsessions.MessageQuery{MessageScope: scope, Limit: 2, Offset: 1})
	if err != nil || len(list) != 2 || list[0]["id"] != "c" || list[1]["id"] != "b" {
		t.Fatalf("visible offset page = %v, %v", list, err)
	}
	first, err := store.Reconcile(t.Context(), call, chatsessions.MessageQuery{MessageScope: scope, Limit: 1})
	if err != nil || len(first.Messages) != 0 || first.NextCursor == nil || *first.NextCursor != "d" || !first.HasMore {
		t.Fatalf("malformed cursor row page = %+v, %v", first, err)
	}
	put(t, b, owner, "/messages/new", message("new", now.Add(time.Minute), nil))
	next, err := store.Reconcile(t.Context(), call, chatsessions.MessageQuery{MessageScope: scope, Limit: 10, Cursor: "d"})
	if err != nil || len(next.Messages) != 3 || next.Messages[0]["id"] != "c" || next.Messages[2]["id"] != "a" ||
		next.NextCursor == nil || *next.NextCursor != "a" || next.HasMore {
		t.Fatalf("continuation = %+v, %v", next, err)
	}
	for _, cursor := range []string{"g", "theirs"} {
		_, cursorErr := store.Reconcile(t.Context(), call, chatsessions.MessageQuery{MessageScope: scope, Limit: 10, Cursor: cursor})
		statusIs(t, cursorErr, http.StatusBadRequest, chatsessions.InvalidCursor)
	}
	count, err := store.Count(t.Context(), call, struct{}{})
	if err != nil || count.Count != 7 {
		t.Fatalf("count = %+v, %v", count, err)
	}
}

func statusIs(t *testing.T, err error, status int, reason apix.Reason) {
	t.Helper()
	response, ok := errors.AsType[*apix.Error](err)
	if !ok || response.Status != status || response.Reason != reason {
		t.Fatalf("error = %v, want %d %s", err, status, reason)
	}
}

func TestEnhancedHistoryAndThumbnailRefusal(t *testing.T) {
	t.Parallel()
	codec := crypt.New(strings.Repeat("test", 8))
	b, store, call, now := fixture(t, &codec)
	// Known answer from the pinned Python encryption helper with a synthetic key and nonce.
	const envelope = "AAECAwQFBgcICQoLdvLONqbLqW0XMjcx+7EP3Qb84WP/KbIMR1RyTLtkhpkPwOea"
	put(t, b, owner, "/messages/e", message("e", now, map[string]any{"text": envelope, "data_protection_level": "enhanced"}))
	req := chatsessions.MessageQuery{Limit: 10}
	rows, err := store.Messages(t.Context(), call, req)
	if err != nil || len(rows) != 1 || rows[0]["text"] != "synthetic plain text" {
		t.Fatalf("enhanced page = %v, %v", rows, err)
	}
	rows, err = store.MobileMessages(t.Context(), call, req)
	if err != nil || len(rows) != 1 || rows[0]["text"] != "synthetic plain text" {
		t.Fatalf("mobile page = %v, %v", rows, err)
	}
	noCodec := New(b.Store, clock.Fixed{T: now}, func() string { return sessionID }, nil)
	_, err = noCodec.Messages(t.Context(), call, req)
	statusIs(t, err, http.StatusServiceUnavailable, chatsessions.HistoryGated)
	put(t, b, owner, "/messages/e", message("e", now, map[string]any{
		"text": strings.Replace(envelope, "AAEC", "AAED", 1), "data_protection_level": "enhanced",
	}))
	_, err = store.Reconcile(t.Context(), call, req)
	statusIs(t, err, http.StatusServiceUnavailable, chatsessions.HistoryGated)
	// A server version that stores this text plain keeps the row's level when it edits the text.
	put(t, b, owner, "/messages/e", message("e", now, map[string]any{"text": "edited", "data_protection_level": "enhanced"}))
	rows, err = store.Messages(t.Context(), call, req)
	if err != nil || len(rows) != 1 || rows[0]["text"] != "edited" {
		t.Fatalf("edited page = %v, %v", rows, err)
	}
	// Rich shapes are served (TestReconcileReplay pins their bytes); a thumbnail this store
	// cannot sign refuses with its own counted reason instead of the history gate.
	put(t, b, owner, "/messages/e", message("e", now, map[string]any{
		"memories": []any{}, "evidence": nil, "chart_data": map[string]any{"type": "bar"},
	}))
	rows, err = store.Messages(t.Context(), call, req)
	if err != nil || len(rows) != 1 {
		t.Fatalf("rich page = %v, %v", rows, err)
	}
	put(t, b, owner, "/messages/e", message("e", now, map[string]any{
		"metadata": `{"attachments":[{"thumbnail":"uid-test-chat/synthetic.png"}]}`,
	}))
	_, err = store.Messages(t.Context(), call, req)
	statusIs(t, err, http.StatusServiceUnavailable, chatsessions.ThumbnailUnsigned)
	refused := 0
	store.WithThumbnails(&Thumbnails{Bucket: "omi-chat-files-test", Refused: func() { refused++ }})
	_, err = store.Messages(t.Context(), call, req)
	statusIs(t, err, http.StatusServiceUnavailable, chatsessions.ThumbnailUnsigned)
	if refused != 1 {
		t.Fatalf("refusals counted = %d", refused)
	}
}

func TestClearAdjustsContextAndIsRepeatable(t *testing.T) {
	t.Parallel()
	b, store, call, now := fixture(t, nil)
	put(t, b, owner, "", map[string]any{"chat_context_generation": 4})
	put(t, b, owner, "/chat_sessions/s1", map[string]any{
		"message_count": 2, "message_ids": []string{"drop", "keep"}, "preview": "drop", "title": "title",
		"shaped_context": map[string]any{"cache": true}, "shaped_context_revision": 5,
	})
	put(t, b, owner, "/messages/row", message("drop", now, nil))
	put(t, b, owner, "/messages/keep", message("keep", now, map[string]any{"plugin_id": "other-app"}))
	put(t, b, other, "/messages/row", message("their row", now, nil))
	count, err := store.Clear(t.Context(), call, chatsessions.MessageScope{})
	if err != nil || count.Count != 1 {
		t.Fatalf("clear = %+v, %v", count, err)
	}
	fields := get(t, b, "/chat_sessions/s1")
	ids, ok := fields["message_ids"].([]any)
	if !ok || len(ids) != 1 || ids[0] != "keep" || fields["message_count"] != int64(1) || fields["title"] != "title" ||
		fields["preview"] != nil || fields["shaped_context"] != nil || fields["shaped_context_revision"] != int64(6) {
		t.Fatalf("cleared session = %v", fields)
	}
	count, err = store.Clear(t.Context(), call, chatsessions.MessageScope{})
	if err != nil || count.Count != 0 || get(t, b, "")["chat_context_generation"] != int64(5) ||
		!b.Exists(t, "users/"+other+"/messages/row") || !b.Exists(t, "users/"+owner+"/messages/keep") {
		t.Fatalf("retry clear = %+v, %v", count, err)
	}
}

func TestProtectedPreviewIsReadAndCleared(t *testing.T) {
	t.Parallel()
	codec := crypt.New(strings.Repeat("test", 8))
	b, store, call, now := fixture(t, &codec)
	// The known answer above: Python's helper, a synthetic key and nonce.
	const envelope = "AAECAwQFBgcICQoLdvLONqbLqW0XMjcx+7EP3Qb84WP/KbIMR1RyTLtkhpkPwOea"
	put(t, b, owner, "", map[string]any{"chat_context_generation": 1})
	put(t, b, owner, "/chat_sessions/s1", map[string]any{
		"title": "title", "preview": nil, "preview_encrypted": envelope, "updated_at": now, "plugin_id": nil,
	})
	put(t, b, owner, "/chat_sessions/s2", map[string]any{
		"title": "title", "preview": nil, "preview_encrypted": "unreadable", "updated_at": now.Add(-time.Hour), "plugin_id": nil,
	})
	put(t, b, owner, "/messages/row", message("row", now, map[string]any{
		"text": envelope, "data_protection_level": "enhanced", "chat_session_id": "s1",
	}))
	one, err := store.Get(t.Context(), call, "s1")
	if err != nil || one.Preview == nil || *one.Preview != "synthetic plain text" {
		t.Fatalf("session = %+v, %v", one, err)
	}
	list, err := store.List(t.Context(), call, chatsessions.SessionList{Limit: 10})
	if err != nil || len(list) != 2 || list[0].Preview == nil || *list[0].Preview != "synthetic plain text" || list[1].Preview != nil {
		t.Fatalf("list = %+v, %v", list, err)
	}
	put(t, b, owner, "/chat_sessions/s2", map[string]any{
		"title": "title", "preview": "newer", "preview_encrypted": envelope, "updated_at": now, "plugin_id": nil,
	})
	if two, err := store.Get(t.Context(), call, "s2"); err != nil || two.Preview == nil || *two.Preview != "newer" {
		t.Fatalf("plain line next to a sealed one = %+v, %v", two, err)
	}
	put(t, b, owner, "/chat_sessions/s3", map[string]any{
		"title": "title", "preview": nil, "preview_encrypted": envelope, "updated_at": now, "plugin_id": nil, "message_count": 0,
	})
	if three, err := store.Get(t.Context(), call, "s3"); err != nil || three.Preview != nil {
		t.Fatalf("sealed line of an empty chat = %+v, %v", three, err)
	}
	if _, err := store.Clear(t.Context(), call, chatsessions.MessageScope{SessionID: "s1"}); err != nil {
		t.Fatal(err)
	}
	if fields := get(t, b, "/chat_sessions/s1"); fields["preview"] != nil || fields["preview_encrypted"] != nil {
		t.Fatalf("cleared session = %v", fields)
	}
}

func TestCascadeAcrossTransactionBoundaryAndFence(t *testing.T) {
	t.Parallel()
	b, store, call, now := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"message_count": 501})
	batch := b.Raw.BulkWriter(t.Context())
	for i := range 500 {
		id := fmt.Sprintf("m%03d", i)
		if _, err := batch.Set(b.Raw.Doc("users/"+owner+"/messages/"+id), message(id, now, nil)); err != nil {
			t.Fatal(err)
		}
	}
	batch.End()
	put(t, b, owner, "/messages/m500", message("m500", now, nil))
	put(t, b, owner, "/messages/other", message("other", now, map[string]any{"chat_session_id": "s2"}))
	put(t, b, other, "/messages/m500", message("m500", now, nil))
	before, err := store.Count(t.Context(), call, struct{}{})
	if err != nil || before.Count != 502 {
		t.Fatalf("cascade fixture = %+v, %v", before, err)
	}
	for range 2 {
		if status, deleteErr := store.Delete(t.Context(), call, "s1"); deleteErr != nil || status.Status != "ok" {
			t.Fatalf("cascade = %+v, %v", status, deleteErr)
		}
	}
	count, err := store.Count(t.Context(), call, struct{}{})
	if err != nil || count.Count != 1 || b.Exists(t, "users/"+owner+"/chat_sessions/s1") ||
		!b.Exists(t, "users/"+other+"/messages/m500") {
		t.Fatalf("cascade count = %+v, %v", count, err)
	}
	b.Mark(t, owner, map[string]any{"wipe_status": "running"})
	if _, clearErr := store.Clear(t.Context(), call, chatsessions.MessageScope{}); !errors.Is(clearErr, docstore.ErrOwnerDeleting) {
		t.Fatalf("owner gate on clear = %v", clearErr)
	}
	if _, countErr := store.Count(t.Context(), call, struct{}{}); !errors.Is(countErr, docstore.ErrOwnerDeleting) {
		t.Fatalf("owner gate on count = %v", countErr)
	}
}

func TestConcurrentClearCountsOneRemoval(t *testing.T) {
	t.Parallel()
	b, store, call, now := fixture(t, nil)
	put(t, b, owner, "", map[string]any{"chat_context_generation": 1})
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"message_count": 1})
	put(t, b, owner, "/messages/m1", message("m1", now, nil))
	type outcome struct {
		deleted chatsessions.Deleted
		err     error
	}
	start := make(chan struct{})
	results := make(chan outcome, 2)
	ctx := t.Context()
	for range 2 {
		go func() {
			<-start
			deleted, err := store.Clear(ctx, call, chatsessions.MessageScope{SessionID: "s1"})
			results <- outcome{deleted, err}
		}()
	}
	close(start)
	total := 0
	for range 2 {
		result := <-results
		if result.err != nil {
			t.Error(result.err)
		}
		total += result.deleted.Count
	}
	if total != 1 || get(t, b, "")["chat_context_generation"] != int64(2) ||
		get(t, b, "/chat_sessions/s1")["message_count"] != int64(0) {
		t.Fatalf("concurrent clear removed %d rows", total)
	}
}

func TestEmptySessionPageAfterOffset(t *testing.T) {
	t.Parallel()
	b, store, call, now := fixture(t, nil)
	put(t, b, other, "/chat_sessions/other", map[string]any{"plugin_id": nil, "updated_at": now})
	put(t, b, owner, "/chat_sessions/first", map[string]any{"plugin_id": nil, "updated_at": now})
	rows, err := store.List(t.Context(), call, chatsessions.SessionList{Limit: 1, Offset: 1})
	if err != nil || rows == nil || len(rows) != 0 {
		t.Fatalf("expected [], got %+v, %v", rows, err)
	}
}

// Python oracle: backend/database/chat.py get_chat_sessions filters and pages
// before _normalize_chat_session fills missing fields. A missing starred reads
// as false but cannot match starred=false. Only a null count reaches the
// message_ids fallback in backend/models/chat_session.py ChatSessionResponse._repair_legacy_session_shape.
func TestDefaultSessionPagesMatchPython(t *testing.T) {
	t.Parallel()
	b, store, _, now := fixture(t, nil)
	kit := apitest.Open(t, chatsessions.Unit(store, store), apitest.Deps{
		Gate: emulatorGate{b.Store}, Limiter: apitest.Unlimited{}, Clock: clock.Fixed{T: now},
	})

	// The page boundary splits an updated_at tie (descending document ID).
	for id, fields := range map[string]map[string]any{
		"a":       {"plugin_id": nil, "updated_at": now, "starred": false, "message_count": nil, "message_ids": []string{"m1", "m2"}},
		"b":       {"plugin_id": nil, "updated_at": now, "message_ids": []string{"m1"}},
		"c":       {"plugin_id": nil, "updated_at": now, "starred": false},
		"old":     {"plugin_id": nil, "updated_at": now.Add(-time.Hour), "starred": true},
		"legacy":  {"plugin_id": nil, "created_at": now},
		"missing": {"updated_at": now, "starred": false},
		"app":     {"plugin_id": "app", "updated_at": now, "starred": false},
	} {
		put(t, b, owner, "/chat_sessions/"+id, fields)
	}

	type row struct {
		id      string
		count   float64
		starred bool
	}
	for _, tc := range []struct {
		query string
		want  []row
	}{
		{"", []row{{"c", 0, false}, {"b", 0, false}, {"a", 2, false}, {"old", 0, true}}},
		{"?limit=2", []row{{"c", 0, false}, {"b", 0, false}}},
		{"?offset=2&limit=2", []row{{"a", 2, false}, {"old", 0, true}}},
		{"?starred=false&offset=1&limit=2", []row{{"a", 2, false}}},
	} {
		path := "/v2/chat-sessions" + tc.query
		body := request(t, kit.Handler(), http.MethodGet, path, "", http.StatusOK)
		var got []map[string]any
		if err := json.Unmarshal(body, &got); err != nil {
			t.Fatal(err)
		}
		if len(got) != len(tc.want) {
			t.Fatalf("%s = %s, want %v", path, body, tc.want)
		}
		for i, want := range tc.want {
			if got[i]["id"] != want.id || got[i]["message_count"] != want.count || got[i]["starred"] != want.starred {
				t.Errorf("%s row %d = %v, want %+v", path, i, got[i], want)
			}
		}
	}
}

func TestReportRefusedAfterAdmission(t *testing.T) {
	t.Parallel()
	b, store, call, now := fixture(t, nil)
	put(t, b, owner, "", map[string]any{"chat_context_generation": 1})
	put(t, b, owner, "/messages/doc", message("logical", now, map[string]any{"sender": "ai"}))
	b.Mark(t, owner, map[string]any{"wipe_status": "running"})
	if _, err := store.Report(t.Context(), call, "logical"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("report during deletion = %v", err)
	}
	if get(t, b, "/messages/doc")["reported"] != nil || get(t, b, "")["chat_context_generation"] != int64(1) {
		t.Fatal("refused report changed history")
	}
}

func TestDeviceLimitUsesSerializedBytes(t *testing.T) {
	t.Parallel()
	_, store, call, _ := fixture(t, nil)
	_, err := store.Deliver(t.Context(), call, chatsessions.DeviceResult{ID: "test", Payload: `{"note":"` + strings.Repeat("🎤", 5500) + `"}`})
	statusIs(t, err, 413, apix.ReasonInvalidRequest)
}

func TestMalformedSessionDate(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/invalid", map[string]any{"created_at": "invalid"})
	_, err := store.Get(t.Context(), call, "invalid")
	statusIs(t, err, 500, chatsessions.StoreFailed)
}

func TestSaveDuringDeletion(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"message_count": 1})
	b.Mark(t, owner, map[string]any{"wipe_status": "running"})
	session, id := "s1", "doc"
	req := chatsessions.SaveRequest{Sender: "ai", Text: "test", Source: "desktop_chat", ClientID: &id, Session: &session}
	if _, err := store.Save(t.Context(), call, req); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("save during deletion = %v", err)
	}
	if b.Exists(t, "users/"+owner+"/messages/doc") || get(t, b, "/chat_sessions/s1")["message_count"] != int64(1) {
		t.Fatal("refused save changed the journal")
	}
}
