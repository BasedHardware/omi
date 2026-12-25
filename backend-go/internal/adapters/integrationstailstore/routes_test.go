package integrationstailstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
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
)

const uid = "integration-owner"

func epoch() time.Time { return time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC) }

var errRejected = errors.New("rejected")

type providers struct {
	refresh, accepted, invalidated atomic.Int32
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
		return "", errRejected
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
func (*providers) Sync(_ context.Context, _ apix.Call, handle *string) (tail.Sync, error) {
	if handle != nil && *handle == "typed" {
		return tail.Sync{Success: true, Posts: 3}, nil
	}
	return tail.Sync{Success: true, Posts: 2}, nil
}

type fixture struct {
	bench docstoretest.Bench
	s     store.Store
	p     *providers
	h     http.Handler
}

func open(t *testing.T) fixture {
	t.Helper()
	var s store.Store
	b := docstoretest.Open(t)
	s.Docs = b.Store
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
	if !strings.HasPrefix(target, "messaging/webhooks") {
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
	f := open(t)
	const meeting = `{"calendar_source":"ios_calendar","calendar_event_id":"evt","title":"test","start_time":"2026-01-02T12:00:00","end_time":"2026-01-02T13:00:00Z","participant_sources":{"expected_calendar":[]}}`
	const snapshot = `{"calendar_source":"ios_calendar","window_start":"2025-11-01","window_end":"2026-03-01"}`
	const root = "users/" + uid
	f.seed(t, root, map[string]any{"name": "test"})
	f.seed(t, root+"/conversations/kept", map[string]any{"started_at": epoch(), "finished_at": epoch().Add(10 * time.Second)})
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
	f := open(t)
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
	f.seed(t, path, map[string]any{"uid": uid, "status": "processing", "processed_files": 5})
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
	f := open(t)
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
	f := open(t)
	for _, r := range []struct{ method, path string }{
		{"POST", "calendar/meetings"}, {"POST", "calendar/meetings/reconcile"}, {"PUT", "calendar/google/calendars"},
		{"GET", "calendar/google/events?max_results=501"}, {"GET", "calendar/capture-gaps"}, {"POST", "messaging/link-proofs"},
		{"PATCH", "messaging/links/invalid"}, {"POST", "import/transcripts"}, {"POST", "import/limitless"},
	} {
		f.send(t, r.method, r.path, "{}", 422, "detail")
	}
	f.send(t, "GET", "calendar/capture-gaps?start=2026-01-01&end=2026-03-01", "", 400, "31 days")
}
func TestX(t *testing.T) {
	f := open(t)
	f.seed(t, "x_connector_users/"+uid, map[string]any{"uid": uid})
	f.seed(t, "users/"+uid+"/integrations/x", map[string]any{"connected": true, "handle": "saved", "access_token": "old"})
	f.send(t, "GET", "x/oauth-url?success_redirect_url=omi-computer://x/callback", "", 200, `"error":"x_oauth_not_configured"`)
	f.send(t, "POST", "x/sync", "", 200, `"new_posts":2`)
	f.send(t, "POST", "x/sync?handle=typed", "", 200, `"new_posts":3`)
	f.send(t, "POST", "x/disconnect", "", 200, "success")
	if f.bench.Exists(t, "x_connector_users/"+uid) || f.read(t, "users/"+uid+"/integrations/x")["access_token"] != "" {
		t.Fatal("disconnect")
	}
}

func TestUpdateFences(t *testing.T) {
	f := open(t)
	f.seed(t, "import_jobs/owned", map[string]any{"uid": uid, "status": "pending"})
	f.bench.Mark(t, uid, map[string]any{"wipe_status": "pending"})
	owner := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	if _, err := f.s.Change(t.Context(), owner, "owned", false); err == nil || f.read(t, "import_jobs/owned")["status"] != "pending" {
		t.Fatal("cancel crossed deletion marker")
	}
	if f.s.Onboard(t.Context(), owner, true, epoch()) == nil {
		t.Fatal("onboarding crossed deletion fence")
	}
	if err := f.s.Disconnect(t.Context(), owner, epoch()); err == nil || f.bench.Exists(t, "users/"+uid+"/integrations/x") {
		t.Fatal("disconnect recreated integration")
	}
}
func TestBoundaries(t *testing.T) {
	f := open(t)
	f.send(t, "POST", "messaging/webhooks/demo", strings.Repeat("a", 1000001), 413, "")
	f.send(t, "POST", "calendar/meetings", `{"title":"title","calendar_event_id":"id","calendar_source":"ios_calendar","start_time":"2026-02-01","end_time":"2026-01-01"}`, 422, "after")
	f.send(t, "POST", "calendar/meetings/reconcile", `{"calendar_source":"google_calendar","window_start":"2026-01-01","window_end":"2026-01-02"}`, 422, "device")
	f.send(t, "POST", "calendar/meetings/reconcile", `{"calendar_source":"ios_calendar","window_start":"2025-01-01","window_end":"2025-01-02"}`, 200, `"removed":0`)
	f.send(t, "GET", "calendar/google/events?time_min=2026-02-01&time_max=2026-01-01", "", 400, "after")
	f.send(t, "PUT", "calendar/google/calendars", `{"account_id":"other","selected_ids":["new"]}`, 409, "changed")
	f.send(t, "POST", "messaging/link-proofs", `{"channel":"invalid!","provider":"demo","kind":"token"}`, 422, "detail")
	f.send(t, "PATCH", "messaging/links/"+strings.Repeat("b", 64), `{"insights":true}`, 404, "Link not found")
}
