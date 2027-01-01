package userstailstore

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const owner = "uid-tail-4"

type providers struct{ events []string }

func (f *providers) event(c apix.Call, s string) error {
	f.events = append(f.events, c.Tenant()+":"+s)
	return c.Err()
}

func (f *providers) PrivacyChange(_ context.Context, c apix.Call, v string) error {
	return f.event(c, v)
}

func (f *providers) InvalidateKeys(_ context.Context, c apix.Call) error {
	return f.event(c, "invalidate")
}

func (f *providers) ConversationMigration(_ context.Context, c apix.Call, v string, ids []string) error {
	return f.event(c, v+strings.Join(ids, ","))
}

func (*providers) Plan(context.Context, apix.Call) (string, error) { return "basic", nil }

func (f *providers) Recordings(_ context.Context, c apix.Call) error { return f.event(c, "recordings") }

func (f *providers) Speech(_ context.Context, c apix.Call, id, name string) error {
	return f.event(c, id+"/"+name)
}

func (f *providers) Promote(_ context.Context, c apix.Call) error { return f.event(c, "promote") }

func (f *providers) NotifyTraining(_ context.Context, c apix.Call) error { return f.event(c, "notify") }

func (*providers) Process(_ context.Context, _ apix.Call, key string) (*userstail.Backlog, error) {
	switch key {
	case "noaccess":
		return nil, userstail.Refuse(404, "Not found")
	case "at-limit":
		return &userstail.Backlog{State: "capped"}, nil
	}
	return &userstail.Backlog{State: "processing"}, nil
}

func (*providers) Purge(_ context.Context, _ apix.Call, id string, _ int64, kind string) (string, error) {
	if id == "retry" {
		return "", errors.New("unavailable")
	}
	return kind, nil
}

func (*providers) Admitted(context.Context, apix.Call) (bool, error) { return true, nil }

func (*providers) Allowance(_ context.Context, _ apix.Call, platform string) (bool, string, error) {
	if platform == "managed" {
		return true, "", nil
	}
	return false, "plan_allowance_exhausted", nil
}

func (*providers) Subscription(_ context.Context, _ apix.Call, h userstail.Client) (userstail.Subscription, error) {
	limit := int64(600)
	return userstail.Subscription{Plan: doc{"plan": "basic", "limits": doc{}}, Plans: []doc{{"title": h.Region}}, Allowance: &userstail.Allowance{Mode: "managed", Limit: &limit}}, nil
}

func (*providers) Quota(context.Context, apix.Call, string) (userstail.Quota, error) {
	limit := 3.0
	return userstail.Quota{Used: 2, Limit: &limit}, nil
}

func (*providers) Prepare(context.Context, apix.Call, bool) (func(context.Context, apix.Call, apix.StreamWriter) error, error) {
	return func(_ context.Context, c apix.Call, w apix.StreamWriter) error {
		if err := c.Err(); err != nil {
			return err
		}
		_, err := w.Write([]byte(`{"export_complete":true}`))
		return err
	}, nil
}

type gate struct{ b docstoretest.Bench }

func (g gate) Status(ctx context.Context, id string) (apix.Marker, error) {
	d, err := g.b.Store.ReadDeletionMarker(ctx, id)
	return apix.Marker{Exists: d != nil, Status: d["wipe_status"]}, err
}

type fixture struct {
	b       docstoretest.Bench
	store   Store
	handler http.Handler
	f       *providers
}

func setup(t *testing.T, redis bool) fixture {
	t.Helper()
	b := docstoretest.Open(t)
	f := &providers{}
	s := Store{Docs: b.Store, Clock: clock.Fixed{T: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)}, Codec: crypt.New(strings.Repeat("x", 32)), SessionID: func() string { return strings.Repeat("a", 32) }, Pepper: []byte("fixture"), Authority: f, Stage: "offline", Reporting: func(string) bool { return true }, Available: func(context.Context, apix.Call, string) (bool, error) { return false, nil }}
	if redis {
		s.Redis = redistest.Open(t, os.Getenv)
	}
	u := userstail.Unit(userstail.Ports{Clock: s.Clock, Profiles: s, Privacy: s, Data: s, Storage: f, Billing: f, Tasks: f, Export: f, Floors: map[string]int{"ios": 12}})
	kit := apitest.Open(t, u, apitest.Deps{Gate: gate{b}, Limiter: apitest.Unlimited{}})
	h := fixture{b, s, kit.Handler(), f}
	h.seed(t, "", doc{"store_recording_permission": true})
	return h
}

func (h fixture) seed(t *testing.T, path string, d doc) {
	t.Helper()
	if _, err := h.b.Raw.Doc("users/"+owner+path).Set(t.Context(), d); err != nil {
		t.Fatal(err)
	}
}

func (h fixture) read(t *testing.T, path string) doc {
	t.Helper()
	snap, err := h.b.Raw.Doc("users/" + owner + path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func (h fixture) check(t *testing.T, request, body string, status int, want string, headers ...string) *httptest.ResponseRecorder {
	t.Helper()
	m, path, _ := strings.Cut(request, " ")
	if !strings.HasPrefix(path, "/") {
		path = "/v1/users/" + path
	}
	req := httptest.NewRequestWithContext(t.Context(), m, path, strings.NewReader(body))
	req.Header.Set("Authorization", apitest.Bearer(owner))
	req.Header.Set("Content-Type", "application/json")
	for i := 0; i < len(headers); i += 2 {
		req.Header.Set(headers[i], headers[i+1])
	}
	w := httptest.NewRecorder()
	h.handler.ServeHTTP(w, req)
	if w.Code != status || !strings.Contains(w.Body.String(), want) {
		t.Fatalf("%s: got %d %.400s, want %d %q", request, w.Code, w.Body, status, want)
	}
	return w
}

func TestProfile(t *testing.T) {
	h := setup(t, false)
	h.check(t, "GET onboarding", "", 200, `"completed":false`)
	if h.read(t, "/onboarding_admission/current")["uid"] != owner {
		t.Fatal("admission")
	}
	h.check(t, "POST private-cloud-sync?value=yes", "", 200, "ok")
	h.check(t, "POST training-data-opt-in", "", 200, "submitted")
	h.check(t, "DELETE store-recording-permission", "", 200, "ok")
	d := h.read(t, "")
	if d["private_cloud_sync_enabled"] != true || d["store_recording_permission"] != false || field[doc](d, "training_data_opt_in")["status"] != "pending_review" {
		t.Fatal(d)
	}
	if strings.Join(h.f.events, ",") != owner+":notify,"+owner+":revoke_recordings,"+owner+":recordings" {
		t.Fatal(h.f.events)
	}
}

func TestPeople(t *testing.T) {
	h := setup(t, false)
	h.seed(t, "/people/p", doc{"speech_samples": []string{"p/a", "p/b"}, "speech_sample_transcripts": []string{"one", "two"}, "speaker_embedding": []float64{1}})
	const path = "DELETE people/p/speech-samples/"
	h.check(t, path+"0", "", 404, "Person not found", "Authorization", apitest.Bearer("other-user"))
	h.check(t, path+"2", "", 404, "Sample not found")
	// Another phone already removed what this one still shows at 0: nothing may be touched.
	for _, gone := range []string{"z", ""} {
		h.check(t, path+"0?sample_id="+gone, "", 409, "Sample list changed")
	}
	if len(h.f.events) != 0 {
		t.Fatal(h.f.events)
	}
	h.check(t, path+"0", "", 200, "ok")
	d := h.read(t, "/people/p")
	if d["speaker_embedding"] != nil || field[[]any](d, "speech_sample_transcripts")[0] != "two" || h.f.events[0] != owner+":p/a" {
		t.Fatal(d, h.f.events)
	}
	h.check(t, path+"0?sample_id=b", "", 200, "ok")
	h.check(t, "DELETE people/p", "", 204, "")
	if h.b.Exists(t, "users/"+owner+"/people/p") {
		t.Fatal("person survived")
	}
}

func TestMigration(t *testing.T) {
	h := setup(t, false)
	h.seed(t, "/memories/m", doc{"content": "private"})
	h.seed(t, "/messages/c", doc{"text": "secret"})
	h.seed(t, "/conversations/shared", doc{"visibility": "shared"})
	const target = `{"target_level":"enhanced"}`
	const finish = "POST migration/requests/data-protection-level/finalize"
	h.check(t, finish, target, 409, "no longer current")
	h.check(t, "POST migration/requests", target, 200, "Migration status set")
	h.check(t, "GET migration/requests?target_level=enhanced", "", 200, `"id":"m"`)
	h.check(t, "POST migration/requests", `{"target_level":"enhanced","type":"memory","id":"m"}`, 200, "ok")
	h.check(t, "POST migration/batch-requests", `{"requests":[{"type":"chat","id":"c","target_level":"enhanced"}]}`, 200, "ok")
	h.check(t, "GET migration/requests?target_level=enhanced", "", 200, `"needs_migration":[]`)
	h.check(t, finish, target, 200, "ok")
	raw, err := h.store.Codec.Open(owner, field[string](h.read(t, "/memories/m"), "content"))
	if err != nil || string(raw) != "private" || h.read(t, "")["data_protection_level"] != "enhanced" {
		t.Fatal(err)
	}
	h.check(t, "POST migration/batch-requests", `{"requests":[{"type":"x","id":"c","target_level":"enhanced"}]}`, 500, "Unknown object")
}

// The level change neither names nor changes a conversation that is answered as missing.
func TestMigrationLeavesAnEarlyRecordingOut(t *testing.T) {
	h := setup(t, false)
	hidden := map[string]doc{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"}, "gone": {"deleted": true},
	}
	batch := BatchMigration{Store: h.store}
	for id, mark := range hidden {
		h.seed(t, "/conversations/"+id, mark)
		h.seed(t, "/conversations/"+id+"/photos/p", doc{"base64": "aGk="})
	}
	h.check(t, "GET migration/requests?target_level=enhanced", "", 200, `"needs_migration":[]`)
	h.seed(t, "/conversations/later", doc{"title": "x"})
	h.check(t, "GET migration/requests?target_level=enhanced", "", 200, `"id":"later"`)
	call := apitest.CallForTest(t, owner)
	if err := batch.Migrate(t.Context(), call, "conversation", "enhanced", []string{"flag", "reason", "gone", "unknown", "later"}); err != nil {
		t.Fatal(err)
	}
	for id := range hidden {
		row, photo := h.read(t, "/conversations/"+id), h.read(t, "/conversations/"+id+"/photos/p")
		if row["data_protection_level"] != nil || photo["base64"] != "aGk=" || photo["data_protection_level"] != nil {
			t.Errorf("%s changed: %v %v", id, row, photo)
		}
	}
	if row := h.read(t, "/conversations/later"); row["data_protection_level"] != "enhanced" {
		t.Error(row)
	}
}

func TestMigrationLeavesAMemoryWithTheMarkOut(t *testing.T) {
	h := setup(t, false)
	marked := map[string]doc{"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"}}
	for id, mark := range marked {
		mark["content"] = "x"
		h.seed(t, "/memories/"+id, mark)
	}
	h.check(t, "GET migration/requests?target_level=enhanced", "", 200, `"needs_migration":[]`)
	h.seed(t, "/memories/later", doc{"content": "x"})
	h.check(t, "GET migration/requests?target_level=enhanced", "", 200, `"id":"later"`)
	for _, id := range []string{"flag", "reason", "later"} {
		h.check(t, "POST migration/requests", `{"type":"memory","id":"`+id+`","target_level":"enhanced"}`, 200, "ok")
		row := h.read(t, "/memories/"+id)
		if moved := row["data_protection_level"] == "enhanced"; moved != (id == "later") || !moved && row["content"] != "x" {
			t.Errorf("%s: %v", id, row)
		}
	}
}

func TestBilling(t *testing.T) {
	h := setup(t, false)
	fp := strings.Repeat("a", 64)
	h.check(t, "POST me/byok-active", `{"fingerprints":{"openai":"`+fp+`"}}`, 200, `"active":true`)
	stored := field[string](field[doc](field[doc](h.read(t, ""), "byok"), "fingerprints"), "openai")
	if len(stored) != 64 || stored == fp {
		t.Fatal("expected peppered fingerprint")
	}
	h.check(t, "DELETE me/byok-active", "", 200, `"active":false`)
	h.check(t, "GET me/subscription", "", 200, "GB", "X-Omi-Storefront-Region", "GB")
	h.check(t, "GET me/usage-quota", "", 200, "66.67")
	h.check(t, "POST processing-backlog/process", "", 200, "processing", "Idempotency-Key", "request1")
	h.check(t, "POST processing-backlog/process", "", 402, "usage_budget_exhausted", "Idempotency-Key", "at-limit")
	h.check(t, "POST processing-backlog/process", "", 404, "Not found", "Idempotency-Key", "noaccess")
	for range 2 {
		h.check(t, "POST me/llm-usage", `{"input_tokens":2,"cost_usd":0.5}`, 200, "ok")
	}
	d := h.read(t, "/llm_usage/2026-01-02")
	if field[doc](d, "desktop_chat")["input_tokens"] != int64(4) || field[doc](d, "desktop_chat_omi")["cost_usd"] != 1.0 {
		t.Fatal(d)
	}
}

func TestCallbackAndExport(t *testing.T) {
	h := setup(t, false)
	const path = "POST /v1/conversations/deletion-batch-purges/run"
	const bearer = "Bearer " + apitest.TestOIDCIdentity
	h.check(t, path, "{}", 403, "")
	h.check(t, path, "{}", 200, "dropped", "Authorization", bearer)
	h.check(t, path, `{"job_id":"abc","generation":1,"kind":"erasure"}`, 200, "erasure", "Authorization", bearer)
	h.check(t, path, `{"job_id":"retry","generation":1}`, 500, "retry", "Authorization", bearer)
	h.check(t, "GET export", "", 200, "export_complete")
	w := h.check(t, "GET export?stream=true", "", 200, "export_complete")
	if w.Header().Get("X-Accel-Buffering") != "no" || w.Header().Get("Cache-Control") != "private, no-store" {
		t.Fatal(w.Header())
	}
}

func TestRedis(t *testing.T) {
	h := setup(t, true)
	uid := redistest.Unique(t, "tail")
	auth := apitest.Bearer(uid)
	h.check(t, "PUT preferences/app?app_id=missing", "", 410, "not accessible", "Authorization", auth)
	h.check(t, "PUT preferences/app?app_id=omi-default-summary", "", 200, "preferred", "Authorization", auth)
	got, exists, err := h.store.Redis.Get(t.Context(), "user:"+uid+":preferred_app")
	if err != nil || !exists || got != "omi-default-summary" {
		t.Fatal(got, err)
	}
	for range 2 {
		h.check(t, "POST client-state", `{"session_id":"a","surface_open":true,"foreground":true,"transcript_visible":false}`, 200, "ok", "Authorization", auth)
	}
	if len(h.f.events) != 1 {
		t.Fatal(h.f.events)
	}
}

func TestFence(t *testing.T) {
	h := setup(t, false)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	h.b.Mark(t, owner, doc{"wipe_status": "pending"})
	h.check(t, "POST private-cloud-sync?value=true", "", 403, "")
	if err := h.store.Sync(t.Context(), c, true); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
	if _, err := h.store.Choice(t.Context(), c, "2026-01", &userstail.Choice{Value: "upgrade", Period: "2026-01"}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
}
