package chatextrasstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"image"
	"image/png"
	"mime/multipart"
	"os"
	"strings"
	"testing"
	"time"

	cx "github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type providers struct {
	budget         cx.Budget
	mint           cx.MintRequest
	secret         cx.Secret
	prompt, reason string
	deleted        bool
	draft          cx.Draft
}

func (p *providers) Snapshot(context.Context, apix.Call, string, string) (cx.Budget, error) {
	return p.budget, nil
}

func (p *providers) App(_ context.Context, _ apix.Call, id string) (string, error) {
	if id == "missing" {
		return "", nil
	}
	return id, nil
}

func (p *providers) Memory(_ context.Context, _ apix.Call, id string) (bool, error) {
	return id == "mine", nil
}

func (p *providers) Create(_ context.Context, _ apix.Call, r cx.MintRequest) (cx.Secret, error) {
	p.mint = r
	return p.secret, nil
}

func (p *providers) Decide(_ context.Context, _ apix.Call, s string) (cx.Decision, error) {
	p.prompt = s
	return cx.Decision{Extract: true, Outcome: "passed"}, nil
}

func (p *providers) Reply(_ context.Context, _ apix.Call, d cx.Draft) (string, string, error) {
	p.draft = d
	return "draft[12]", p.reason, nil
}

func (p *providers) Upload(_ context.Context, c apix.Call, f cx.Frames) (cx.Upload, error) {
	if f.Name != "movie.mov" || len(f.Images) != 1 || len(f.Times) != 1 {
		return cx.Upload{}, errors.New("bad frames")
	}
	return cx.Upload{Name: "movie.jpg", SheetID: "sheet", Thumbnail: c.Tenant() + "/thumb", Transcript: "private", StripID: "strip", Duration: f.Duration, Size: 55}, nil
}

func (p *providers) Sign(context.Context, apix.Call, string) (string, error) { return "signed", nil }

func (p *providers) Delete(context.Context, apix.Call, cx.Upload) error { p.deleted = true; return nil }

func (p *providers) RestoreMemory(context.Context, apix.Call, Inverse) (bool, error) {
	return false, nil
}

func (p *providers) Refresh(context.Context, apix.Call, Inverse) error { return nil }

type app struct {
	docstoretest.Bench
	store   *Store
	p       cx.Ports
	stub    *providers
	uid, id string
	headers map[string]string
}

func setup(t *testing.T, redis bool) *app {
	t.Helper()
	s := &Store{Clock: clock.Fixed{T: time.Date(2026, 12, 12, 10, 0, 0, 0, time.UTC)}, Codec: crypt.New(strings.Repeat("x", 32))}
	uid := "owner"
	if redis {
		s.Redis = redistest.Open(t, os.Getenv)
		uid = redistest.Unique(t, "user")
	}
	b := docstoretest.Open(t)
	s.DB = b.Store
	token := "ephemeral"
	stub := &providers{budget: cx.Budget{Plan: "basic"}, secret: cx.Secret{Token: &token, Expiry: json.RawMessage("1234")}}
	s.Effects = stub
	p := cx.Ports{Clock: s.Clock, Store: s, Journal: s, Billing: Monthly{Store: s, Catalog: stub}, Retrieval: stub, Mint: stub, Media: CachedMedia{Media: stub, Redis: s.Redis, Bucket: "files"}, Generator: stub, Judge: stub, OpenAI: true, Gemini: true}
	return &app{Bench: b, store: s, p: p, stub: stub, uid: uid, headers: map[string]string{}, id: strings.Repeat("a", 32)}
}

func (a *app) doc(path string) string { return "users/" + a.uid + path }

func (a *app) put(t *testing.T, path string, m row) {
	t.Helper()
	if _, err := a.Raw.Doc(a.doc(path)).Set(t.Context(), m); err != nil {
		t.Fatal(err)
	}
}

func (a *app) read(t *testing.T, path string) row {
	t.Helper()
	snap, err := a.Raw.Doc(a.doc(path)).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func (a *app) call(t *testing.T, path, body string) (apix.Output, error) {
	t.Helper()
	for _, r := range cx.Unit(a.p).Routes {
		if r.Pattern != path {
			continue
		}
		c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Unit: "chatextras", Method: r.Method, Pattern: path, Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid}})
		return r.Handle(t.Context(), c, apix.Input{Body: []byte(body), Header: func(k string) string { return a.headers[k] }, Path: func(string) string { return a.id }})
	}
	t.Fatal(path)
	return apix.Output{}, errors.New("unknown route")
}

func (a *app) check(t *testing.T, path, body string, status int, want string) apix.Output {
	t.Helper()
	o, err := a.call(t, path, body)
	raw, e := json.Marshal(o.Body)
	if err != nil || e != nil || o.Status != status || !strings.Contains(string(raw), want) {
		t.Fatalf("%s got %d %s %v %v want %d %s", path, o.Status, raw, err, e, status, want)
	}
	return o
}

const (
	session   = "/v2/realtime/session"
	usage     = "/v2/realtime/usage"
	admission = "/v1/screen-task/admission"
	gate      = "/v1/screen-task/gate"
	generate  = "/v2/chat/generate-reply"
	video     = "/v2/files/video"
	undo      = "/v1/chat/receipts/{receipt_id}/undo"
	validate  = "/v1/chat-first/blocks/validate"
)

func TestChatFirst(t *testing.T) {
	a := setup(t, false)
	a.put(t, "/task_intelligence_control/state", row{"account_generation": 2})
	a.put(t, "/action_items/t", row{"description": "ok"})
	const common = `{"source_surface":"main_chat","owner_fence":"owner","control_generation":2`
	const task = `{"task_id":"t","type":"taskCard"}`
	const prefix = common + `,"run_id":"run","attempt_id":"a","blocks":[`
	a.check(t, validate, prefix+task+"]}", 200, "cfb_3e7ea085afc5d5f1f01b8bdd")
	a.check(t, validate, prefix+task+","+task+"]}", 200, "invalid_request")
	a.check(t, validate, prefix+`{"type":"memoryReviewCard","items":[{"memory_id":"mine","content":""},{"memory_id":"other","content":""}]}]}`, 200, "entity_unavailable")
	a.put(t, "/action_items/t", row{"is_locked": true})
	a.check(t, validate, prefix+task+"]}", 200, "entity_unavailable")
	a.check(t, validate, "{}", 200, "invalid_request")
	a.check(t, "/v1/chat/materialize-prompts", common+"}", 200, `{"intents":[]}`)
	a.check(t, "/v2/chat/materialize-prompts", common+"}", 200, `"receipt_outcomes":[]`)
	a.check(t, "/v1/chat/materialize-prompts", strings.ReplaceAll(common, "owner\"", "other\"")+"}", 404, "Not found")
	a.check(t, "/v2/chat/materialize-prompts", strings.ReplaceAll(common, "2", "1")+"}", 409, "generation mismatch")
	def := common + `,"continuity_key":"same","subject":{"kind":"task","id":"t"},"question":{"type":"questionCard","question_id":"q","text":"?","options":[{"option_id":"a","label":"yes","prepared_answer":"ok"}],"subject":{"kind":"task","id":"t"}}}`
	a.check(t, "/v1/chat/deferrals", def, 200, a.store.DeferralID(a.uid, "same"))
}

func TestSessionAndQuota(t *testing.T) {
	a := setup(t, false)
	const body = `{"provider":"openai"}`
	a.check(t, session, body, 200, `"expires_at":"1234","model":"gpt-realtime-2"`)
	path := fmt.Sprintf("/realtime_sessions/%x", sha256.Sum256([]byte("ephemeral")))
	m := a.read(t, path)
	if m["token"] != nil || m["model"] != "gpt-realtime-2" {
		t.Fatal(m)
	}
	a.check(t, session, `{"provider":"openai","server_model":true}`, 200, `"model":"gpt-realtime-2.1"`)
	a.check(t, session, `{"provider":"gemini"}`, 200, `"model":"gemini-3.1-flash-live-preview"`)
	if a.stub.mint.Uses != 1 || a.stub.mint.StartBy != "2026-12-12T10:02:00Z" || a.stub.mint.Expires != "2026-12-12T10:30:00Z" {
		t.Fatal(a.stub.mint)
	}
	a.check(t, session, `{"provider":"other"}`, 400, "bad_provider")
	a.p.OpenAIVoiceMinimum = map[string]string{"macos": "0.12.500"}
	for _, tc := range []struct {
		platform, version, body string
		status                  int
	}{
		{"macos", "0.12.499", body, 503},
		{"macos", "0.12.499+12499", body, 503},
		{"macos", "", body, 503},
		{"macos", "unknown", body, 503},
		{"macos", "0.12.500", body, 200},
		{"macos", "v0.13.0+13000-macos", body, 200},
		{"macos", "0.12.499", `{"provider":"gemini"}`, 200},
		{"macos", "", `{"provider":"openai","server_model":true}`, 200},
		{"windows", "0.0.1", body, 200},
		{"", "", body, 200},
	} {
		a.headers = map[string]string{"X-App-Platform": tc.platform, "X-App-Version": tc.version}
		want := `"token":"ephemeral"`
		if tc.status == 503 {
			want = "provider_not_configured"
		}
		a.check(t, session, tc.body, tc.status, want)
	}
	a.headers = nil
	a.p.Gemini = false
	a.check(t, session, `{"provider":"gemini"}`, 503, "provider_not_configured")
	a.stub.secret = cx.Secret{Status: 429, Code: "quota", Message: "slow"}
	a.check(t, session, body, 429, "provider_quota_exceeded")
	capAt := 1.0
	a.put(t, "/llm_usage/2026-12-11", row{"backend_chat": row{"quota_questions": 1}})
	a.stub.budget = cx.Budget{ValidatedBYOK: true, Limit: &capAt, Used: 1}
	a.check(t, session, body, 402, "quota_exceeded")
	a.check(t, usage, body, 402, "quota_exceeded")
	a.stub.budget.Overage = true
	a.check(t, usage, body, 204, "null")
}

func TestUsageRace(t *testing.T) {
	a := setup(t, false)
	const body = `{"provider":"openai","input_text_tokens":2,"input_audio_tokens":3,"input_cached_tokens":1,"output_audio_tokens":-3,"turn_id":"same"}`
	results := make(chan int, 4)
	for range 4 {
		go func() {
			o, err := a.call(t, usage, body)
			if err != nil {
				t.Error(err)
			}
			results <- o.Status
		}()
	}
	for range 4 {
		if n := <-results; n != 204 {
			t.Error(n)
		}
	}
	path := "/llm_usage/2026-12-12"
	m := a.read(t, path)
	if child(m, "backend_chat")["quota_questions"] != int64(1) || child(m, "desktop_chat")["total_tokens"] != int64(6) || child(m, "desktop_chat")["cost_usd"] != 0.000100 {
		t.Fatal(m)
	}
	for range 2 {
		a.check(t, usage, `{"provider":"old","output_text_tokens":1}`, 204, "null")
	}
	a.check(t, usage, `{"provider":"old","input_text_tokens":-4}`, 204, "null")
	m = a.read(t, path)
	if child(m, "desktop_chat")["quota_questions"] != int64(2) || child(m, "desktop_chat")["call_count"] != int64(3) {
		t.Fatal(m)
	}
}

func TestDeletionFence(t *testing.T) {
	a := setup(t, false)
	a.Mark(t, a.uid, row{"wipe_status": "pending"})
	a.check(t, usage, `{"provider":"openai","input_text_tokens":1,"turn_id":"x"}`, 502, "null")
	a.check(t, session, `{"provider":"openai"}`, 200, "ephemeral")
	if a.Exists(t, a.doc("/llm_usage/2026-12-12")) || a.Exists(t, a.doc(fmt.Sprintf("/realtime_sessions/%x", sha256.Sum256([]byte("ephemeral"))))) {
		t.Fatal("blocked write")
	}
	if _, err := a.call(t, undo, ""); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
}

func (a *app) multipart(t *testing.T, times, duration string) string {
	t.Helper()
	var b bytes.Buffer
	w := multipart.NewWriter(&b)
	part, err := w.CreateFormFile("frames", "frame.jpg")
	if err != nil {
		t.Fatal(err)
	}
	if err = png.Encode(part, image.NewRGBA(image.Rect(0, 0, 2, 2))); err != nil {
		t.Fatal(err)
	}
	for k, v := range map[string]string{"frame_times": times, "duration_seconds": duration, "name": "../movie.mov"} {
		if err = w.WriteField(k, v); err != nil {
			t.Fatal(err)
		}
	}
	if err = w.Close(); err != nil {
		t.Fatal(err)
	}
	a.headers["Content-Type"] = w.FormDataContentType()
	return b.String()
}

func TestVideo(t *testing.T) {
	a := setup(t, true)
	a.check(t, video, a.multipart(t, "[true]", "2"), 400, "one time")
	a.check(t, video, a.multipart(t, "[1]", "36001"), 422, "duration_seconds")
	o := a.check(t, video, a.multipart(t, "[1]", "2"), 200, "signed")
	files := value[[]row](o.Body)
	if len(files) != 1 || len(value[row](files[0]["video"])) != 1 {
		t.Fatal(o)
	}
	m := a.read(t, "/files/"+str(files[0]["id"]))
	plain, err := a.store.Codec.Open(a.uid, str(child(m, "video")["transcript"]))
	if err != nil || string(plain) != "private" || m["size"] != int64(55) {
		t.Fatal(m, err)
	}
	a.Mark(t, a.uid, row{"wipe_status": "pending"})
	if _, err = a.call(t, video, a.multipart(t, "[1]", "2")); !errors.Is(err, docstore.ErrOwnerDeleting) || !a.stub.deleted {
		t.Fatal(err, a.stub.deleted)
	}
}
