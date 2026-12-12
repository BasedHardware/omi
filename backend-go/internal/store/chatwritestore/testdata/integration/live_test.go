package integration

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/chatwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type services struct {
	removed []fields
	calls   int
	score   float64
	during  func()
}

func (s *services) Initial(_ context.Context, _ apix.Call, r api.InitialRequest) (api.Greeting, error) {
	s.calls++
	if s.during != nil {
		s.during()
	}
	return api.Greeting{StoredText: "sealed:" + r.SessionID, Protection: "enhanced"}, nil
}

func (*services) Reveal(_ context.Context, _ apix.Call, m fields) (string, error) {
	if !strings.HasPrefix(fmt.Sprint(m["text"]), "sealed:") {
		return "", errors.New("not protected")
	}
	return "hello", nil
}

func (s *services) Feedback(_ context.Context, _ apix.Call, _ string, v float64) { s.score = v }

func (*services) Transcribe(_ context.Context, _ apix.Call, r api.AudioRequest) (api.Transcript, error) {
	if len(r.PCM) > 0 && (r.SampleRate != 16000 || r.Channels != 1 || !slices.Equal(r.Keywords, []string{"Omi", "Sam"})) {
		return api.Transcript{}, errors.New("PCM options")
	}
	if len(r.Files) > 0 && r.Language != "fr" {
		return api.Transcript{}, errors.New("form language")
	}
	return api.Transcript{Text: "speech"}, nil
}

func (*services) Upload(_ context.Context, _ apix.Call, op string, u api.Upload, v2 bool) (api.Attachment, error) {
	if strings.Contains(u.Name, "/") || len(u.Data) == 0 {
		return api.Attachment{}, errors.New("unsafe upload")
	}
	a := api.Attachment{ProviderID: op, Name: u.Name, MIME: u.MIME, Thumbnail: "object"}
	if v2 && u.Name == "clip.mp4" {
		a.Video = fields{"duration_seconds": 2.5, "transcript": "sealed", "strip_file_id": "private"}
	}
	return a, nil
}

func (*services) Sign(_ context.Context, _ apix.Call, key string) (string, error) {
	return "signed/" + key, nil
}

func (s *services) Remove(_ context.Context, _ apix.Call, _ string, files []fields) error {
	s.removed = files
	return nil
}

type bench struct {
	docstoretest.Bench
	repo repository
	h    http.Handler
	svc  *services
	uid  string
}

func open(t *testing.T, redis bool) bench {
	t.Helper()
	r := repository{}
	uid := "owner"
	if redis {
		r.redis = redistest.Open(t, os.Getenv)
		uid = redistest.Unique(t, "owner")
	}
	db := docstoretest.Open(t)
	r.db = db.Store
	svc := &services{}
	u := api.Unit(api.Ports{Sessions: r, Messages: r, Delivery: r, Services: svc, Blobs: svc, Clock: clock.Fixed{T: time.Unix(12345, 0)}})
	h := apitest.Handler(u, apitest.Deps{Gate: r, Limiter: apitest.Unlimited{}})
	b := bench{db, r, h, svc, uid}
	b.seed(t, "", fields{"name": "test"})
	return b
}

func (b bench) root() string { return "users/" + b.uid }

func (b bench) seed(t *testing.T, path string, data fields) {
	t.Helper()
	if _, err := b.Raw.Doc(b.root()+path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func (b bench) read(t *testing.T, path string) fields {
	t.Helper()
	d, err := b.Raw.Doc(b.root() + path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return d.Data()
}

func (b bench) request(ctx context.Context, method, url, body, content, key string) *httptest.ResponseRecorder {
	req := httptest.NewRequestWithContext(ctx, method, url, strings.NewReader(body))
	req.Header.Set("Authorization", apitest.Bearer(b.uid))
	req.Header.Set("Content-Type", content)
	req.Header.Set("X-App-Platform", "Mobile")
	req.Header.Set("X-App-Version", "1.2.3+45")
	req.Header.Set("Idempotency-Key", key)
	w := httptest.NewRecorder()
	b.h.ServeHTTP(w, req)
	return w
}

func (b bench) call(t *testing.T, method, url, body string, status int) fields {
	t.Helper()
	w := b.request(t.Context(), method, url, body, "application/json", url)
	var data fields
	if w.Code != status || json.Unmarshal(w.Body.Bytes(), &data) != nil {
		t.Fatalf("%s %s: %d %s", method, url, w.Code, w.Body.String())
	}
	return data
}

func TestSessions(t *testing.T) {
	b := open(t, false)
	const url = "/v2/chat-sessions"
	first := b.call(t, "POST", url, `{"app_id":"a"}`, 200)
	again := b.call(t, "POST", url, `{"app_id":"a"}`, 200)
	id := fmt.Sprint(first["id"])
	if again["id"] != id || first["title"] != "New Chat" || first["plugin_id"] != "a" {
		t.Fatal(first, again)
	}
	target := url + "/" + id
	patch := b.call(t, "PATCH", target, `{"title":"New","starred":true}`, 200)
	if patch["title"] != "New" || patch["starred"] != true {
		t.Fatal(patch)
	}
	b.seed(t, "/messages/m", fields{"chat_session_id": id})
	b.seed(t, "/messages/other", fields{"chat_session_id": "other"})
	foreign := b
	foreign.uid = "foreign"
	foreign.call(t, "PATCH", target, `{}`, 404)
	foreign.call(t, "DELETE", target, "", 200)
	if !b.Exists(t, b.root()+"/messages/m") {
		t.Fatal("foreign cascade")
	}
	b.call(t, "DELETE", target, "", 200)
	b.call(t, "DELETE", target, "", 200)
	if b.Exists(t, b.root()+"/messages/m") || !b.Exists(t, b.root()+"/messages/other") {
		t.Fatal("wrong cascade")
	}
	b.call(t, "PATCH", target, `{}`, 404)
}

func TestReport(t *testing.T) {
	for _, v := range []string{"v1", "v2"} {
		t.Run(v, func(t *testing.T) {
			b := open(t, false)
			base := "/" + v + "/messages/"
			b.seed(t, "/chat_sessions/s", fields{"shaped_context": "stale"})
			b.seed(t, "/messages/physical", fields{"sender": "ai", "id": "logical", "session_id": "s"})
			b.seed(t, "/messages/h", fields{"sender": "human", "id": "h"})
			b.call(t, "POST", base+"h/report", "", 400)
			b.call(t, "POST", base+"physical/report", "", 404)
			url := base + "logical/report"
			foreign := b
			foreign.uid = "other"
			foreign.call(t, "POST", url, "", 404)
			b.call(t, "POST", url, "", 200)
			b.call(t, "POST", url, "", 400)
			s := b.read(t, "/chat_sessions/s")
			if s["shaped_context"] != nil || s["shaped_context_revision"] != int64(1) || b.read(t, "")["chat_context_generation"] != int64(1) || b.read(t, "/messages/physical")["reported"] != true {
				t.Fatal(s)
			}
		})
	}
}

func TestRating(t *testing.T) {
	b := open(t, false)
	b.seed(t, "/messages/r", fields{"id": "public", "langsmith_run_id": "run", "client_message_id": "notification:focus:12345678", "app_id": "a"})
	url := "/v2/messages/public/rating"
	foreign := b
	foreign.uid = "other"
	foreign.call(t, "PATCH", url, `{"rating":1}`, 200)
	if b.read(t, "/messages/r")["rating"] != nil {
		t.Fatal("foreign rate")
	}
	for range 2 {
		b.call(t, "PATCH", url, `{"rating":-1,"reason":"other","comment":" why "}`, 200)
	}
	if b.read(t, "/messages/r")["rating"] != int64(-1) || b.svc.score != 0 {
		t.Fatal("rating")
	}
	for _, col := range []string{"analytics", "feedback_events"} {
		docs, err := b.Raw.Collection(col).Documents(t.Context()).GetAll()
		if err != nil || len(docs) != 1 {
			t.Fatal(col, len(docs), err)
		}
		data := docs[0].Data()
		if data["uid"] != b.uid || data["app_build"] != "45" || data["platform"] != "mobile" || data["value"] != int64(-1) {
			t.Fatal(data)
		}
		if col == "analytics" && (data["notification_kind"] != "focus" || data["comment"] != nil) {
			t.Fatal(data)
		}
		if col == "feedback_events" && data["comment"] != "why" {
			t.Fatal(data)
		}
	}
	b.call(t, "PATCH", url, `{"rating":null}`, 200)
	if b.read(t, "/messages/r")["rating"] != nil || b.svc.score != 0.5 {
		t.Fatal("clear rating")
	}
}

func TestInitialAndClear(t *testing.T) {
	for _, v := range []string{"v1", "v2"} {
		t.Run(v, func(t *testing.T) {
			b := open(t, false)
			base := "/" + v
			initial := base + "/initial-message?plugin_id=a"
			msg := b.call(t, "POST", initial, "", 200)
			docPath := "/messages/" + fmt.Sprint(msg["id"])
			stored := b.read(t, docPath)
			if stored["text"] == "hello" {
				t.Fatal("unprotected text")
			}
			stored["private_trace"] = "private"
			b.seed(t, docPath, stored)
			replay := b.call(t, "POST", initial, "", 200)
			if replay["private_trace"] != nil || replay["text"] != "hello" {
				t.Fatal("replay projection")
			}
			if b.svc.calls != 1 || msg["text"] != "hello" || msg["id"] != replay["id"] {
				t.Fatal(msg)
			}
			id := fmt.Sprint(msg["chat_session_id"])
			path := "/chat_sessions/" + id
			s := b.read(t, path)
			s["file_ids"] = []string{"one"}
			b.seed(t, path, s)
			b.seed(t, "/files/one", fields{"openai_file_id": "first"})
			b.seed(t, "/files/two", fields{"openai_file_id": "second"})
			b.seed(t, "/messages/other", fields{"chat_session_id": "other", "plugin_id": "a"})
			clearURL := base + "/messages?app_id=a&chat_session_id=ignored"
			if v == "v2" {
				b.call(t, "DELETE", base+"/messages?chat_session_id=missing", "", 404)
				clearURL = base + "/messages?app_id=wrong&chat_session_id=" + id
			}
			fresh := b.call(t, "DELETE", clearURL, "", 200)
			b.call(t, "DELETE", clearURL, "", 200)
			if b.svc.calls != 2 || fresh["app_id"] != "a" || (fresh["chat_session_id"] == id) != (v == "v2") {
				t.Fatal(fresh)
			}
			if b.Exists(t, b.root()+path) != (v == "v2") || b.Exists(t, b.root()+"/messages/"+fmt.Sprint(msg["id"])) || !b.Exists(t, b.root()+"/messages/other") {
				t.Fatal("clear scope")
			}
			if len(b.svc.removed) != 1 || b.Exists(t, b.root()+"/files/one") || !b.Exists(t, b.root()+"/files/two") {
				t.Fatal("attachment scope")
			}
		})
	}
}

func TestDeletionFence(t *testing.T) {
	b := open(t, false)
	b.svc.during = func() { b.Mark(t, b.uid, fields{"wipe_status": "pending"}) }
	b.call(t, "POST", "/v2/initial-message", "", 403)
	b.call(t, "POST", "/v2/chat-sessions", "{}", 403)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: b.uid}})
	if _, _, err := b.repo.Session(t.Context(), call, "x", fields{}, true, time.Unix(1, 0)); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
	docs, err := b.Raw.Doc(b.root()).Collection("messages").Documents(t.Context()).GetAll()
	if err != nil || len(docs) != 0 {
		t.Fatal("post-marker write", err)
	}
}

func TestMedia(t *testing.T) {
	b := open(t, false)
	var buf bytes.Buffer
	writer := multipart.NewWriter(&buf)
	if err := writer.WriteField("language", "fr"); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"../photo.png", "clip.mp4"} {
		part, err := writer.CreateFormFile("files", name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = part.Write([]byte("bytes")); err != nil {
			t.Fatal(err)
		}
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	for _, url := range []string{"/v1/files", "/v2/files"} {
		w := b.request(t.Context(), "POST", url, buf.String(), writer.FormDataContentType(), "upload")
		again := b.request(t.Context(), "POST", url, buf.String(), writer.FormDataContentType(), "upload")
		if again.Code != 200 || again.Body.String() != w.Body.String() {
			t.Fatal("file replay")
		}
		var rows []fields
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &rows) != nil || len(rows) != 2 || strings.Contains(w.Body.String(), "private") {
			t.Fatal(w.Code, w.Body.String())
		}
		if rows[0]["name"] != "photo.png" || rows[0]["thumbnail"] != "signed/object" || rows[1]["name"] != "clip.mp4" {
			t.Fatal(rows)
		}
		saved := b.read(t, "/files/"+fmt.Sprint(rows[1]["id"]))
		if saved["thumbnail"] != "object" || (saved["video"] != nil) != (url == "/v2/files") {
			t.Fatal(saved)
		}
	}
	url := "/v2/voice-message/transcribe"
	for _, w := range []*httptest.ResponseRecorder{
		b.request(t.Context(), "POST", url, buf.String(), writer.FormDataContentType(), "form"),
		b.request(t.Context(), "POST", url+"?keywords=Omi,omi,x,Sam", "pcm", "application/octet-stream", "pcm")} {
		if w.Code != 200 || !strings.Contains(w.Body.String(), "speech") {
			t.Fatal(w.Body.String())
		}
	}
}

func TestShare(t *testing.T) {
	b := open(t, true)
	b.seed(t, "/messages/doc", fields{"id": "m"})
	url := "/v2/messages/share"
	body := `{"message_ids":["m","m"]}`
	other := b
	other.uid = "other"
	other.call(t, "POST", url, body, 404)
	data := b.call(t, "POST", url, body, 200)
	token := fmt.Sprint(data["token"])
	if len(token) != 32 || data["url"] != "https://h.omi.me/chat/"+token {
		t.Fatal(data)
	}
	key := "chat_share:" + token
	raw, ok, err := b.repo.redis.Get(t.Context(), key)
	if err != nil || !ok || !strings.Contains(raw, b.uid) || !strings.Contains(raw, `["m","m"]`) {
		t.Fatal(raw, err)
	}
	ttl, err := b.repo.redis.Do(t.Context(), "TTL", key)
	if err != nil || ttl.Int < 2591990 || ttl.Int > 2592000 {
		t.Fatal(ttl, err)
	}
}

func TestDevice(t *testing.T) {
	b := open(t, true)
	ctx := t.Context()
	suffix := b.uid + ":expected"
	if err := b.repo.redis.SetEX(ctx, "device_tool_inflight:"+suffix, "1", time.Minute); err != nil {
		t.Fatal(err)
	}
	url := "/v2/messages/device-tool/expected/result"
	body := `{"result":{"ok":true}}`
	foreign := b
	foreign.uid = "other"
	foreign.call(t, "POST", url, body, 404)
	codes := make([]int, 2)
	var wg sync.WaitGroup
	for i := range codes {
		wg.Go(func() { codes[i] = b.request(ctx, "POST", url, body, "application/json", "").Code })
	}
	wg.Wait()
	slices.Sort(codes)
	if !slices.Equal(codes, []int{200, 404}) {
		t.Fatal(codes)
	}
	raw, ok, err := b.repo.redis.Get(ctx, "device_tool_result:"+suffix)
	if err != nil || !ok || raw != `{"ok": true}` {
		t.Fatal(raw, err)
	}
	ttl, err := b.repo.redis.Do(ctx, "TTL", "device_tool_result:"+suffix)
	if err != nil || ttl.Int < 590 || ttl.Int > 600 {
		t.Fatal(ttl, err)
	}
}
