package chatread

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	ct "github.com/BasedHardware/omi/backend-go/internal/adapters/chatreadstore/chatreadtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type scope struct {
	ct.Live
	uid string
}

func (s scope) Tenant() string { return s.uid }

func fixture(t *testing.T, b docstoretest.Bench, get func(context.Context, string) (string, bool, error)) Ports {
	t.Helper()
	read := ct.Bind(b.Store.ReadTenant)
	r := ct.Reader{Read: func(ctx context.Context, live ct.Live, visit func(ct.Snapshot) error) error {
		return read(ctx, live, visit)
	}, Get: get}
	// Obtain the platform sentinel from a separate blocked tenant on this emulator.
	b.Mark(t, "blocked", row{"wipe_status": "queued"})
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "blocked"}})
	r.Deleting = read(t.Context(), call, func(ct.Snapshot) error { t.Error("blocked owner allowed"); return nil })
	if r.Deleting == nil {
		t.Fatal("missing deletion refusal")
	}
	return Ports{
		History: func(ctx context.Context, c apix.Call, app, session string, n, offset int) ([]row, bool, error) {
			return r.History(ctx, c, app, session, n, offset)
		},
		Shared: func(ctx context.Context, c apix.Call, token string) (string, string, []row, bool, error) {
			return r.Shared(ctx, token, func(uid string) ct.Live { return scope{c, uid} })
		},
		Codec: crypt.New(strings.Repeat("k", 32)), Bucket: "test-files",
		Sign: func(_ context.Context, _ apix.Call, path string) (string, error) { return "signed/" + path, nil },
	}
}

func server(t *testing.T, p Ports) http.Handler {
	t.Helper()
	u, err := Unit(p)
	if err != nil {
		t.Fatal(err)
	}
	if len(u.Routes) != 2 || u.Routes[0].Policy.Effect != apix.EffectReadWithCache || u.Routes[1].Policy.Effect != apix.EffectPureRead {
		t.Fatal("route effects")
	}
	return apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
}

func request(t *testing.T, h http.Handler, path, uid string, status int) string {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	if uid != "" {
		r.Header.Set("Authorization", apitest.Bearer(uid))
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != status {
		t.Fatalf("%s: %d want %d: %s", path, w.Code, status, w.Body.String())
	}
	return strings.TrimSpace(w.Body.String())
}

func put(t *testing.T, b docstoretest.Bench, path string, data row) {
	t.Helper()
	if _, err := b.Raw.Doc("users/"+path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func message(id string, created any) row {
	return row{"id": id, "text": "hello", "sender": "ai", "type": "text", "created_at": created, "plugin_id": nil, "private": "hidden"}
}

func TestHistory(t *testing.T) {
	b := docstoretest.Open(t)
	h := server(t, fixture(t, b, nil))
	const path = "/v2/messages"
	request(t, h, path, "", 401)
	if got := request(t, h, path, "alice", 200); got != "[]" {
		t.Fatal(got)
	}
	for _, q := range []string{"limit=0", "limit=1001", "limit=", "offset=-1", "limit=1.5", "limit=x&offset=-2"} {
		if got := request(t, h, path+"?"+q, "alice", 422); !strings.Contains(got, "query") {
			t.Fatal(got)
		}
	}
	put(t, b, "bob/chat_sessions/private", row{"plugin_id": nil})
	put(t, b, "bob/messages/other", message("other", 100))
	for _, id := range []string{"private", "missing", "a%2Fb"} {
		if got := request(t, h, path+"?chat_session_id="+id, "alice", 404); got != `{"detail":"Chat session not found"}` {
			t.Fatal(got)
		}
	}
	put(t, b, "alice/messages/main", message("main", 10))
	m := message("app", 11)
	m["plugin_id"] = "music"
	put(t, b, "alice/messages/app", m)
	for q, want := range map[string]string{"?plugin_id=music": "app", "?app_id=&plugin_id=music": "app", "?app_id=null&plugin_id=music": "main", "?app_id=no&app_id=music&limit=2&limit=1.0": "app", "?cursor=ignored": "main"} {
		got := request(t, h, path+q, "alice", 200)
		if !strings.Contains(got, `"id":"`+want+`"`) || strings.Contains(got, "other") {
			t.Fatal(got)
		}
	}
	if got := request(t, h, path+"?offset=1", "alice", 200); got != "[]" {
		t.Fatal(got)
	}
}

func TestSessionAttachments(t *testing.T) {
	b := docstoretest.Open(t)
	h := server(t, fixture(t, b, nil))
	now := time.Unix(1, 123000000).UTC()
	put(t, b, "alice/chat_sessions/x", row{"plugin_id": "music", "created_at": now, "id": "x"})
	put(t, b, "alice/chat_sessions/y", row{"plugin_id": "music", "created_at": now, "id": "y"})
	put(t, b, "alice/chat_sessions/z", row{"plugin_id": "legacy", "id": "x"})
	for _, id := range []string{"x", "y"} {
		m := message(id, now)
		m["chat_session_id"] = id
		m["files_id"] = []string{"missing", "f", "f"}
		m["memories_id"] = []string{"c"}
		m["metadata"] = `{"attachments":[{"thumbnail":"bob/private"}],"resources":[{"thumbnailURL":"alice/card"}]}`
		put(t, b, "alice/messages/"+id, m)
	}
	put(t, b, "alice/files/f", row{"id": "f", "name": "photo", "mime_type": "image/jpeg", "openai_file_id": "file", "created_at": now, "thumbnail": "alice/thumb", "secret": "hidden"})
	put(t, b, "alice/conversations/c", row{"id": "c", "structured": row{"title": "title", "emoji": "!", "other": "hidden"}, "created_at": now})
	for q, want := range map[string]string{"app_id=music": "y", "plugin_id=legacy": "x", "chat_session_id=x&app_id=music": "x"} {
		got := request(t, h, "/v2/messages?"+q, "alice", 200)
		for _, s := range []string{`"id":"` + want + `"`, "signed/alice/card", "1970-01-01T00:00:01.123000Z", `"title":"title"`} {
			if !strings.Contains(got, s) {
				t.Fatalf("missing %s in %s", s, got)
			}
		}
		if strings.Contains(got, "hidden") || strings.Contains(got, "bob") || strings.Count(got, "signed/alice/thumb") != 2 {
			t.Fatal(got)
		}
	}
}

func TestShare(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	b := docstoretest.Open(t)
	p := fixture(t, b, redis.Get)
	h := server(t, p)
	key := redistest.Unique(t, "chat")
	path := "/v2/messages/shared/" + key
	set := func(value string) {
		if _, err := redis.Do(t.Context(), "SET", "chat_share:"+key, value, "EX", "60"); err != nil {
			t.Fatal(err)
		}
	}
	if got := request(t, h, path, "", 404); got != `{"detail":"Share link expired or not found"}` {
		t.Fatal(got)
	}
	set("broken")
	request(t, h, path, "", 404)
	set(`{"uid":"alice","display_name":"A","message_ids":["gone"]}`)
	if got := request(t, h, path, "", 200); got != `{"count":0,"messages":[],"sender_name":"A"}` {
		t.Fatal(got)
	}
	m := message("a", time.Unix(1, 0).UTC())
	encrypted, err := p.Codec.Seal("alice", []byte("decrypted"))
	if err != nil {
		t.Fatal(err)
	}
	m["text"], m["data_protection_level"], m["reported"] = encrypted, "enhanced", true
	put(t, b, "alice/messages/other-key", m)
	put(t, b, "alice/messages/b", message("b", 2))
	put(t, b, "alice/messages/bad", row{"id": "bad"})
	put(t, b, "bob/messages/a", message("a", 99))
	set(`{"uid":"alice","display_name":"A","message_ids":["b","bad","gone","a","b"]}`)
	got := request(t, h, path+"?uid=bob", "bob", 200)
	const first = `{"created_at":"1970-01-01T00:00:02+00:00","id":"b","sender":"ai","text":"hello"}`
	const second = `{"created_at":"1970-01-01T00:00:01+00:00","id":"a","sender":"ai","text":"decrypted"}`
	if got != `{"count":3,"messages":[`+first+","+second+","+first+`],"sender_name":"A"}` {
		t.Fatal(got)
	}
	b.Mark(t, "alice", row{"wipe_status": "queued"})
	request(t, h, path, "", 404)
	p.Shared = func(context.Context, apix.Call, string) (string, string, []row, bool, error) {
		return "", "", nil, false, errors.New("unavailable")
	}
	if got := request(t, server(t, p), path, "", 503); got != `{"detail":"Shared chat unavailable"}` {
		t.Fatal(got)
	}
}

func TestWire(t *testing.T) {
	p := Ports{}
	raw := message("m", int64(1700000000123))
	raw["metadata"] = `{"content_blocks":[{"type":"answer"}]}`
	raw["app_id"] = "app"
	raw["plugin_id"] = "old"
	got, ok := p.message("u", raw, false)
	if !ok {
		t.Fatal("valid message rejected")
	}
	data, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	for _, s := range []string{`"created_at":"2023-11-14T22:13:20.123000Z"`, `"rating":null`, `"files":[]`, `"memories":[]`, `"content_blocks":[{"type":"answer"}]`, `"plugin_id":"app"`, `"reported":false`, `"evidence":null`} {
		if !strings.Contains(string(data), s) {
			t.Fatalf("missing %s in %s", s, data)
		}
	}
	for k, v := range (row{"id": nil, "created_at": "bad", "type": "bogus", "sender": "user", "files_id": nil, "rating": "a", "metadata": row{}, "content_blocks": []any{false}}) {
		invalid := message("a", int64(1))
		invalid[k] = v
		if _, ok := p.message("u", invalid, false); ok {
			t.Errorf("accepted malformed %s", k)
		}
	}
}

func TestVisibleHistory(t *testing.T) {
	b := docstoretest.Open(t)
	h := server(t, fixture(t, b, nil))
	for i, id := range []string{"last", "bad", "first", "reported", "automatic"} {
		m := message(id, i)
		switch id {
		case "bad":
			delete(m, "text")
		case "reported":
			m["reported"] = true
		case "automatic":
			m["message_source"] = "proactive_notification"
		}
		put(t, b, "alice/messages/"+id, m)
	}
	for q, want := range map[string]string{"limit=1": "first", "limit=1&offset=1": "", "limit=2&offset=1": "last", "limit=1000&offset=2": "last"} {
		got := request(t, h, "/v2/messages?"+q, "alice", 200)
		var rows []row
		if err := json.Unmarshal([]byte(got), &rows); err != nil {
			t.Fatal(err)
		}
		if want == "" && got != "[]" || want != "" && (len(rows) != 1 || rows[0]["id"] != want) {
			t.Errorf("%s got %s", q, got)
		}
	}
}

func TestRichWire(t *testing.T) {
	raw := message("a", int64(2))
	ref := row{"id": " a ", "kind": "Screen", "state": "available", "frame_id": "f", "secret": "hidden"}
	raw["evidence"] = row{"schema_version": int64(2), "references": []any{ref}}
	raw["chart_data"] = row{"chart_type": "line", "title": "stats", "datasets": []any{}}
	raw["files"] = []any{row{"name": "clip", "id": "v", "mime_type": "video/mp4", "openai_file_id": "file", "video": row{"duration_seconds": 2.5}, "created_at": int64(1)}}
	p := Ports{}
	msg, ok := p.message("a", raw, false)
	data, err := json.Marshal(msg)
	if !ok || err != nil || strings.Contains(string(data), "hidden") {
		t.Fatal(string(data), err)
	}
	for _, want := range []string{`"state":"unknown"`, `"x_label":null`, `"duration_seconds":2.5`, `"frame_times":[]`} {
		if !strings.Contains(string(data), want) {
			t.Fatal(string(data))
		}
	}
	raw["evidence"] = row{"references": []any{ref, ref}}
	if _, ok := p.message("a", raw, false); ok {
		t.Fatal("duplicate evidence")
	}
}
