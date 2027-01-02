package integrationstailstore_test

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	store "github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	tail "github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const uid = "integration-owner"

func epoch() time.Time { return time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC) }

type providers struct {
	refresh, initial, exchange, accepted, invalidated atomic.Int32
}

func (p *providers) Catalog(context.Context, apix.Call) (tail.Catalog, error) {
	if p.refresh.Load() == 0 {
		return tail.Catalog{}, tail.ErrExpired
	}
	return tail.Catalog{Account: "acct", Calendars: []tail.Calendar{{ID: "new", Available: true}}, Selected: []string{"old"}}, nil
}
func (p *providers) Refresh(context.Context, apix.Call) error    { p.refresh.Add(1); return nil }
func (p *providers) Invalidate(context.Context, apix.Call) error { p.invalidated.Add(1); return nil }
func (*providers) Events(_ context.Context, _ apix.Call, q tail.EventQuery) ([]tail.Event, error) {
	a := epoch()
	return []tail.Event{
		{ID: "covered", Start: a, End: a.Add(time.Hour), Title: q.Search},
		{ID: "gap", Start: a.Add(time.Hour), End: a.Add(2 * time.Hour)},
		{ID: "declined", Excluded: true, Start: a, End: a.Add(time.Hour)},
	}, nil
}
func (*providers) Start(_ context.Context, _ apix.Call, u tail.Upload) (string, error) {
	if string(u.Data) != "data" || u.Language != "en" {
		return "", tail.ErrDisabled
	}
	return "started", nil
}
func (*providers) Mint(_ context.Context, _ apix.Call, r tail.LinkRequest) (tail.Proof, error) {
	return tail.Proof{Proof: "sample", Kind: r.Kind, Expires: epoch().Add(time.Hour)}, nil
}
func (*providers) Unlink(context.Context, apix.Call, string) error { return nil }
func (*providers) Verify(in apix.Input, _ time.Time) *apix.Error {
	if in.Header("Signature") != "valid" || string(in.Body) != "signed" {
		return &apix.Error{Reason: apix.ReasonUnauthenticated, Status: 401, Detail: "Invalid webhook signature"}
	}
	return nil
}
func (p *providers) Accept(context.Context, apix.Call, []byte) error { p.accepted.Add(1); return nil }
func (p *providers) Exchange(_ context.Context, _ apix.Call, code, verifier string) (tail.Tokens, error) {
	p.exchange.Add(1)
	if code != "abc" || len(verifier) != 86 {
		return tail.Tokens{}, tail.ErrDisabled
	}
	return tail.Tokens{Access: "sample", Handle: "example"}, nil
}
func (p *providers) Initial(context.Context, apix.Call, string) error { p.initial.Add(1); return nil }
func (*providers) Sync(context.Context, apix.Call) (tail.Sync, error) {
	return tail.Sync{Success: true, Posts: 2}, nil
}

type fixture struct {
	bench docstoretest.Bench
	s     store.Store
	p     *providers
	h     http.Handler
}

func open(t *testing.T, redis bool) fixture {
	t.Helper()
	var s store.Store
	if redis {
		s.Redis = redistest.Open(t, os.Getenv)
	}
	b := docstoretest.Open(t)
	s.Docs = b.Store
	s.ClientID = "client"
	s.Callback = "https://example.invalid/callback"
	p := &providers{}
	u := tail.Unit(tail.Ports{Calendar: s, Settings: s, State: s, Jobs: s, Clock: clock.Fixed{T: epoch()}, Google: p, Imports: p, Messaging: p, X: p, Hooks: map[string]tail.Webhook{"demo": p}})
	kit := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return fixture{b, s, p, kit.Handler()}
}
func (f fixture) seed(t *testing.T, path string, data map[string]any) {
	t.Helper()
	if _, err := f.bench.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}
func (f fixture) read(t *testing.T, path string) map[string]any {
	t.Helper()
	d, err := f.bench.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return d.Data()
}
func (f fixture) send(t *testing.T, method, target, payload string, status int, contains string) string {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), method, "/v1/"+target, strings.NewReader(payload))
	if !strings.HasPrefix(target, "x/oauth/callback") && !strings.HasPrefix(target, "messaging/webhooks") {
		r.Header.Set("Authorization", apitest.Bearer(uid))
	}
	r.Header.Set("Content-Type", "application/json")
	if strings.HasPrefix(payload, "--part") {
		r.Header.Set("Content-Type", "multipart/form-data; boundary=part")
	}
	r.Header.Set("Signature", "valid")
	w := httptest.NewRecorder()
	f.h.ServeHTTP(w, r)
	if w.Code != status || !strings.Contains(w.Body.String(), contains) {
		t.Fatalf("%s %s got %d %s, want %d %q", method, target, w.Code, w.Body, status, contains)
	}
	return w.Body.String()
}

func TestCalendar(t *testing.T) {
	f := open(t, false)
	const meeting = `{"calendar_source":"ios_calendar","calendar_event_id":"evt","title":"test","start_time":"2026-01-02T12:00:00","end_time":"2026-01-02T13:00:00Z","participant_sources":{"expected_calendar":[]}}`
	const snapshot = `{"calendar_source":"ios_calendar","window_start":"2025-11-01","window_end":"2026-03-01"}`
	const root = "users/" + uid
	f.seed(t, root, map[string]any{"name": "test"})
	f.seed(t, root+"/conversations/kept", map[string]any{"started_at": epoch(), "finished_at": epoch().Add(10 * time.Second)})
	// Rows the owner cannot open do not count as recorded time.
	for id, hidden := range map[string]map[string]any{"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"}, "deleted": {"deleted": true}} {
		hidden["started_at"], hidden["finished_at"] = epoch().Add(time.Hour), epoch().Add(2*time.Hour)
		f.seed(t, root+"/conversations/"+id, hidden)
	}
	first := f.send(t, "POST", "calendar/meetings", meeting, 200, "Meeting stored")
	var stored map[string]string
	if err := json.Unmarshal([]byte(first), &stored); err != nil {
		t.Fatal(err)
	}
	doc := root + "/meetings/" + stored["meeting_id"]
	f.send(t, "POST", "calendar/meetings/reconcile", snapshot, 200, `"removed":1`)
	if f.read(t, doc)["removed_at"] == nil {
		t.Fatal("missing tombstone")
	}
	f.send(t, "POST", "calendar/meetings/reconcile", snapshot, 200, `"removed":0`)
	f.send(t, "POST", "calendar/meetings", meeting, 200, stored["meeting_id"])
	row := f.read(t, doc)
	if row["removed_at"] != nil || row["participant_sources"] != nil || row["duration_minutes"] != int64(60) {
		t.Fatal(row)
	}
	f.send(t, "POST", "calendar/onboarding/skip", "", 200, "skipped")
	f.send(t, "POST", "calendar/onboarding/reset", "", 200, "reset")
	if f.read(t, root+"/integrations/google_calendar")["onboarding_skipped"] != false {
		t.Fatal("skip survived reset")
	}
	f.send(t, "GET", "calendar/google/calendars", "", 200, "acct")
	f.send(t, "PUT", "calendar/google/calendars", `{"account_id":"acct","selected_ids":["new","new","old"]}`, 200, `["new","old"]`)
	if f.p.refresh.Load() != 1 || f.p.invalidated.Load() != 1 || f.read(t, root)["google_calendar_read_selections"] == nil {
		t.Fatal("selection")
	}
	f.send(t, "PUT", "calendar/google/calendars", `{"account_id":"acct","selected_ids":["unknown"]}`, 409, "unavailable")
	f.send(t, "GET", "calendar/google/events?q=search", "", 200, "search")
	gaps := f.send(t, "GET", "calendar/capture-gaps?start=2026-01-01&end=2026-01-02", "", 200, `"gap"`)
	if strings.Contains(gaps, "covered") || strings.Contains(gaps, "declined") {
		t.Fatal(gaps)
	}
}
func TestImports(t *testing.T) {
	f := open(t, false)
	file := func(name string) string {
		return "--part\r\nContent-Disposition: form-data; name=\"file\"; filename=\"" + name + "\"\r\n\r\ndata\r\n--part--\r\n"
	}
	f.send(t, "POST", "import/limitless", file("a.zip"), 200, "limitless")
	f.send(t, "POST", "import/transcripts?language=invalid!&origin=plaud", file("a.VTT"), 200, "transcript_files")
	f.send(t, "POST", "import/transcripts?origin=unknown", file("a.txt"), 400, "origin")
	f.send(t, "POST", "import/limitless", file("a.txt"), 400, "ZIP")
	f.send(t, "DELETE", "import/limitless/conversations", "", 200, `"deleted_count":0`)
	const path = "import_jobs/job"
	f.seed(t, path, map[string]any{"uid": "someone", "status": "processing"})
	f.send(t, "POST", "import/jobs/job/cancel", "", 403, "authorized")
	f.seed(t, path, map[string]any{"id": "job", "uid": uid, "status": "processing", "processed_files": 5})
	f.send(t, "DELETE", "import/jobs/job", "", 409, "Cancel")
	f.send(t, "POST", "import/jobs/job/cancel", "", 200, `"processed_files":5`)
	if f.read(t, path)["status"] != "cancelled" {
		t.Fatal("active after cancel")
	}
	f.send(t, "POST", "import/jobs/job/cancel", "", 409, "pending")
	f.send(t, "DELETE", "import/jobs/job", "", 200, "ok")
	f.send(t, "DELETE", "import/jobs/job", "", 404, "not found")
}
func TestMessaging(t *testing.T) {
	f := open(t, false)
	id := strings.Repeat("a", 64)
	link := "messaging/links/" + id
	f.send(t, "POST", "messaging/link-proofs", `{"channel":"test","provider":"demo","kind":"code"}`, 200, "sample")
	f.seed(t, "users/"+uid+"/channel_links/"+id, map[string]any{"voice_notes": true})
	f.seed(t, "channel_identities/"+id, map[string]any{"uid": uid})
	f.send(t, "PATCH", link, `{"insights":false}`, 200, "updated")
	if f.read(t, "channel_identities/"+id)["insights"] != false || f.read(t, "users/"+uid+"/channel_links/"+id)["voice_notes"] != true {
		t.Fatal("partial patch")
	}
	f.send(t, "DELETE", link, "", 200, "unlinked")
	f.send(t, "DELETE", "messaging/links/invalid", "", 404, "Link")
	f.send(t, "POST", "messaging/webhooks/missing", "signed", 404, "unavailable")
	f.send(t, "POST", "messaging/webhooks/demo", "tampered", 401, "signature")
	f.send(t, "POST", "messaging/webhooks/demo", "signed", 202, "accepted")
	if f.p.accepted.Load() != 1 {
		t.Fatal("unsigned delivery")
	}
}
func TestValidation(t *testing.T) {
	f := open(t, false)
	for _, r := range []struct{ method, path string }{
		{"POST", "calendar/meetings"}, {"POST", "calendar/meetings/reconcile"}, {"PUT", "calendar/google/calendars"},
		{"GET", "calendar/google/events?max_results=501"}, {"GET", "calendar/capture-gaps"}, {"POST", "messaging/link-proofs"},
		{"PATCH", "messaging/links/invalid"}, {"POST", "import/transcripts"}, {"POST", "import/limitless"},
	} {
		f.send(t, r.method, r.path, "{}", 422, "detail")
	}
	f.send(t, "GET", "calendar/capture-gaps?start=2026-01-01&end=2026-03-01", "", 400, "31 days")
}
func (f fixture) nonce(t *testing.T) string {
	t.Helper()
	raw := f.send(t, "GET", "x/oauth-url?success_redirect_url=omi://x/callback", "", 200, "S256")
	var response struct {
		URL string `json:"auth_url"`
	}
	if err := json.Unmarshal([]byte(raw), &response); err != nil {
		t.Fatal(err)
	}
	u, err := url.Parse(response.URL)
	if err != nil {
		t.Fatal(err)
	}
	state := u.Query().Get("state")
	if len(state) != 43 || len(u.Query().Get("code_challenge")) != 43 {
		t.Fatal("missing PKCE")
	}
	return state
}
func TestX(t *testing.T) {
	f := open(t, true)
	f.send(t, "GET", "x/oauth-url?success_redirect_url=javascript:bad", "", 200, "invalid_redirect_url")
	cb := "x/oauth/callback?code=abc&state=" + f.nonce(t)
	f.send(t, "GET", cb, "", 200, "omi://x/callback?status=success")
	f.send(t, "GET", cb, "", 200, "invalid_state")
	if f.p.exchange.Load() != 1 || f.p.initial.Load() != 1 || !f.bench.Exists(t, "x_connector_users/"+uid) {
		t.Fatal("expected one exchange and admission")
	}
	f.send(t, "POST", "x/sync", "", 200, `"new_posts":2`)
	f.send(t, "POST", "x/disconnect", "", 200, "success")
	if f.bench.Exists(t, "x_connector_users/"+uid) || f.read(t, "users/"+uid+"/integrations/x")["access_token"] != "" {
		t.Fatal("disconnect")
	}
}
func TestStateRaceAndFence(t *testing.T) {
	f := open(t, true)
	state := f.nonce(t)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	results := make(chan tail.Grant, 8)
	for range 8 {
		go func() {
			g, err := f.s.Consume(t.Context(), c, state)
			if err != nil {
				t.Error(err)
			}
			results <- g
		}()
	}
	var winner tail.Grant
	n := 0
	for range 8 {
		if g := <-results; g.Owner != "" {
			winner = g
			n++
		}
	}
	if n != 1 {
		t.Fatalf("%d consumers", n)
	}
	cb := "x/oauth/callback?code=abc&state=" + f.nonce(t)
	f.bench.Mark(t, uid, map[string]any{"wipe_status": "pending"})
	f.send(t, "GET", cb, "", 200, "invalid_state")
	if f.p.exchange.Load() != 0 {
		t.Fatal("deleted owner exchanged")
	}
	if f.s.Connect(t.Context(), c, winner, tail.Tokens{Access: "test"}, epoch()) == nil || f.bench.Exists(t, "users/"+uid+"/integrations/x") {
		t.Fatal("callback crossed deletion fence")
	}
	owner := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	if f.s.Onboard(t.Context(), owner, true, epoch()) == nil {
		t.Fatal("onboarding crossed deletion fence")
	}
}

func TestUpdateFences(t *testing.T) {
	f := open(t, false)
	f.seed(t, "import_jobs/owned", map[string]any{"uid": uid, "status": "pending"})
	f.bench.Mark(t, uid, map[string]any{"wipe_status": "pending"})
	owner := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	if _, err := f.s.Change(t.Context(), owner, "owned", false); err == nil || f.read(t, "import_jobs/owned")["status"] != "pending" {
		t.Fatal("cancel crossed deletion marker")
	}
	if err := f.s.Disconnect(t.Context(), owner, epoch()); err == nil || f.bench.Exists(t, "users/"+uid+"/integrations/x") {
		t.Fatal("disconnect recreated integration")
	}
}
func TestCallbackFailure(t *testing.T) {
	f := open(t, true)
	state := f.nonce(t)
	ttl, exists, expires, err := f.s.Redis.TTL(t.Context(), "x_oauth_state:"+state)
	if err != nil || !exists || !expires || ttl <= 0 || ttl > 10*time.Minute {
		t.Fatalf("state lifetime %v %v", ttl, err)
	}
	f.send(t, "GET", "x/oauth/callback?code=bad&state="+state, "", 200, "exchange_failed")
	f.send(t, "GET", "x/oauth/callback?code=abc&state="+state, "", 200, "invalid_state")
	if f.p.initial.Load() != 0 || f.bench.Exists(t, "users/"+uid+"/integrations/x") {
		t.Fatal("failed exchange connected")
	}
	html := f.send(t, "GET", "x/oauth/callback?error=%3Cscript%3Ebad", "", 200, "Connection cancelled")
	if strings.Contains(html, "<script>bad") {
		t.Fatal("unescaped error")
	}
}
func TestBoundaries(t *testing.T) {
	f := open(t, false)
	f.send(t, "POST", "messaging/webhooks/demo", strings.Repeat("a", 1000001), 413, "")
	f.send(t, "POST", "calendar/meetings", `{"title":"title","calendar_event_id":"id","calendar_source":"ios_calendar","start_time":"2026-02-01","end_time":"2026-01-01"}`, 422, "after")
	f.send(t, "POST", "calendar/meetings/reconcile", `{"calendar_source":"google_calendar","window_start":"2026-01-01","window_end":"2026-01-02"}`, 422, "device")
	f.send(t, "POST", "calendar/meetings/reconcile", `{"calendar_source":"ios_calendar","window_start":"2025-01-01","window_end":"2025-01-02"}`, 200, `"removed":0`)
	f.send(t, "GET", "calendar/google/events?time_min=2026-02-01&time_max=2026-01-01", "", 400, "after")
	f.send(t, "PUT", "calendar/google/calendars", `{"account_id":"other","selected_ids":["new"]}`, 409, "changed")
	f.send(t, "POST", "messaging/link-proofs", `{"channel":"invalid!","provider":"demo","kind":"token"}`, 422, "detail")
	f.send(t, "PATCH", "messaging/links/"+strings.Repeat("b", 64), `{"insights":true}`, 404, "Link not found")
}

func TestCalendarOnboarding(t *testing.T) {
	f := open(t, false)
	u := tail.CalendarOnboarding(f.s, clock.Fixed{T: epoch()})
	f.h = apitest.Open(t, u, apitest.Deps{
		Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity,
	}).Handler()
	const doc = "users/" + uid + "/integrations/google_calendar"
	const prefix = "calendar/onboarding/"
	f.send(t, "POST", prefix+"skip", "", 200, `{"skipped":true}`)
	row := f.read(t, doc)
	if row["onboarding_skipped"] != true || row["created_at"] != epoch() || row["updated_at"] != epoch() {
		t.Fatal("incorrect initial skip")
	}
	created := epoch().Add(-time.Hour)
	f.seed(t, doc, map[string]any{
		"created_at": created, "access_token": "keep", "connected": true,
		"reauth_required": true, "reauth_reason": "expired",
	})
	f.send(t, "POST", prefix+"skip", "", 200, `{"skipped":true}`)
	row = f.read(t, doc)
	if row["reauth_required"] != true || row["reauth_reason"] != "expired" {
		t.Fatal("skip cleared reconnect state")
	}
	f.send(t, "POST", prefix+"reset", "", 200, `{"reset":true}`)
	row = f.read(t, doc)
	reason, present := row["reauth_reason"]
	if row["onboarding_skipped"] != false || row["reauth_required"] != false || !present || reason != nil ||
		row["created_at"] != created || row["updated_at"] != epoch() || row["access_token"] != "keep" || row["connected"] != true {
		t.Fatal("reset must merge only the prompt and reconnect fields")
	}
	f.bench.Mark(t, uid, map[string]any{"wipe_status": "pending"})
	if f.s.Onboard(t.Context(), apitest.CallForTest(t, uid), true, epoch()) == nil || f.read(t, doc)["onboarding_skipped"] != false {
		t.Fatal("skip crossed deletion fence")
	}
}
