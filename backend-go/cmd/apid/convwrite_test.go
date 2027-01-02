package main

import (
	"encoding/json"
	"maps"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestRecordingActions(t *testing.T) {
	b := docstoretest.Open(t)
	s := livepoll.New(b.Store, nil, clock.System{}, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), func(string) (string, bool) { return "", false }, nil)
	kit := apitest.Open(t, convwrite.Actions(s), apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	ctx := t.Context()
	doc := b.Raw.Doc("users/owner/conversations/source")
	result, err := doc.Set(ctx, map[string]any{"recording": true, "id": "source", "created_at": time.Unix(100, 0)})
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range []struct{ method, path string }{
		{"GET", "share-recipients"}, {"GET", "analytics"}, {"PATCH", "title?title=new"}, {"PATCH", "starred?starred=true"}, {"PATCH", "visibility?value=public"}, {"DELETE", "calendar-event"},
	} {
		req := httptest.NewRequestWithContext(ctx, r.method, "/v1/conversations/source/"+r.path, nil)
		req.Header.Set("Authorization", apitest.Bearer("owner"))
		resp := httptest.NewRecorder()
		kit.Handler().ServeHTTP(resp, req)
		if resp.Code != 404 {
			t.Errorf("%s: got %d", r.path, resp.Code)
		}
	}
	after, err := doc.Get(ctx)
	if err != nil || !after.UpdateTime.Equal(result.UpdateTime) {
		t.Fatalf("recording changed: %v", err)
	}
}

func TestCappedLockRefusal(t *testing.T) {
	t.Setenv("SUBSCRIPTION_LAUNCH_DATE", "2020-01-01")
	fs := docstoretest.Open(t)
	b := batch{docs: fs.Store, metrics: prometheus.NewRegistry(), secret: "test-encryption-secret-for-e2e-testing-32chars!"}
	u, err := b.convwrite()
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, u, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	ctx := t.Context()
	user := fs.Raw.Doc("users/owner")
	note := user.Collection("conversations").Doc("source")
	now := time.Now()
	before, err := note.Set(ctx, map[string]any{"id": "source", "is_locked": true, "created_at": now, "status": "completed"})
	if err != nil {
		t.Fatal(err)
	}
	patch := func(want int) {
		t.Helper()
		req := httptest.NewRequestWithContext(ctx, "PATCH", "/v1/conversations/source/title?title=new", nil)
		req.Header.Set("Authorization", apitest.Bearer("owner"))
		resp := httptest.NewRecorder()
		kit.Handler().ServeHTTP(resp, req)
		if resp.Code != want {
			t.Fatalf("title status %d, want %d", resp.Code, want)
		}
	}
	patch(402) // No plan.
	sub := map[string]any{"plan": "plus", "status": "active", "current_period_end": now.Add(time.Hour).Unix()}
	if _, err = user.Set(ctx, map[string]any{"subscription": sub}); err != nil {
		t.Fatal(err)
	}
	usage := user.Collection("hourly_usage").Doc("hour")
	at := now.UTC()
	setUsage := func(seconds any) {
		t.Helper()
		fields := map[string]any{"year": at.Year(), "month": int(at.Month()), "id": at.Format("2006-01-02-15"), "transcription_seconds": seconds}
		if _, setErr := usage.Set(ctx, fields); setErr != nil {
			t.Fatal(setErr)
		}
	}
	setUsage(90000)
	patch(402)
	setUsage("bad")
	patch(503)
	after, err := note.Get(ctx)
	if err != nil || !after.UpdateTime.Equal(before.UpdateTime) {
		t.Fatalf("locked note changed: %v", err)
	}
	checkActionRefusal(t, b.metrics)
}

func checkActionRefusal(t *testing.T, reg *prometheus.Registry) {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() != "omi_apid_conversation_read_refused_total" {
			continue
		}
		for _, metric := range family.GetMetric() {
			labels := map[string]string{}
			for _, label := range metric.GetLabel() {
				labels[label.GetName()] = label.GetValue()
			}
			if labels["route"] == "convwrite" && labels["reason"] == "paid_lock_heal" && metric.GetCounter().GetValue() == 1 {
				return
			}
		}
	}
	t.Fatal("expected one counted paid lock refusal")
}

func TestLivePreviewDoesNotEnroll(t *testing.T) {
	ctx := t.Context()
	fs := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	codec := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
	const owner = "live-preview-owner"
	t.Setenv("CONVERSATIONS_V3", "on")
	t.Setenv("CONVERSATIONS_V3_STAGE", "all")
	t.Setenv("CONVERSATIONS_V3_HOLDOUT", "off")
	for _, admitted := range []bool{false, true} {
		if admitted {
			t.Setenv("CONVERSATIONS_V3_UID_ALLOWLIST", owner)
		} else {
			t.Setenv("CONVERSATIONS_V3_UID_ALLOWLIST", "")
		}
		s := livepoll.New(fs.Store, redis, clock.System{}, codec, os.LookupEnv, nil)
		kit := apitest.Open(t, convwrite.Actions(s), apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
		sealed, err := codec.Seal(owner, []byte("Draft"))
		if err != nil {
			t.Fatal(err)
		}
		at := time.Now().Add(-time.Minute)
		source := fs.Raw.Doc("users/" + owner + "/conversations/source")
		if _, err = source.Set(ctx, map[string]any{"sync_content_revision": 1}); err != nil {
			t.Fatal(err)
		}
		doc := fs.Raw.Doc("users/" + owner + "/conversations/card")
		rec, err := doc.Set(ctx, map[string]any{
			"status": "in_progress", "tile_state": "live", "started_at": at, "finished_at": at, "created_at": at,
			"structured": map[string]any{"title": "Heading"}, "v3_recording_ids": []string{"source"},
			"v3_derived": true, "sync_content_revision": 1, "v3_live_title_state": "published",
			"v3_early_name": map[string]any{"ciphertext": sealed, "covered": 1, "sources": []any{map[string]any{"sync_content_revision": 1}}},
		})
		if err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequestWithContext(ctx, "GET", "/v1/conversations/live/preview", nil)
		req.Header.Set("Authorization", apitest.Bearer(owner))
		req.Header.Set("X-Omi-App-Channel", "beta")
		resp := httptest.NewRecorder()
		kit.Handler().ServeHTTP(resp, req)
		var body struct {
			V3           bool `json:"v3"`
			Conversation *struct {
				Structured map[string]string `json:"structured"`
				IDs        []string          `json:"v3_recording_ids"`
			} `json:"conversation"`
		}
		if err = json.Unmarshal(resp.Body.Bytes(), &body); err != nil || resp.Code != 200 || body.V3 != admitted || (body.Conversation != nil) != admitted {
			t.Fatalf("unexpected admission %t, status %d, error %v", body.V3, resp.Code, err)
		}
		if admitted && (body.Conversation.Structured["overview"] != "Draft" || len(body.Conversation.IDs) != 1) {
			t.Fatal("expected the current overview and source")
		}
		if admitted {
			if _, err = source.Set(ctx, map[string]any{"sync_content_revision": 2}); err != nil {
				t.Fatal(err)
			}
			resp = httptest.NewRecorder()
			kit.Handler().ServeHTTP(resp, req.Clone(ctx))
			body.Conversation = nil
			if err = json.Unmarshal(resp.Body.Bytes(), &body); err != nil || body.Conversation == nil || body.Conversation.Structured["overview"] != "" {
				t.Fatal("stale overview")
			}
		}
		for _, prefix := range []string{"episodes:client_seen:", "conversations_v3:client_capable:"} {
			if mark, err := redis.Do(ctx, "EXISTS", prefix+owner); err != nil || mark.Int != 0 {
				t.Fatalf("preview wrote admission, error %v", err)
			}
		}
		if after, err := doc.Get(ctx); err != nil || !after.UpdateTime.Equal(rec.UpdateTime) {
			t.Fatalf("preview changed recording: %v", err)
		}
	}
}

func TestConversationActionLaunchDate(t *testing.T) {
	fs := docstoretest.Open(t)
	for _, date := range []string{"", "bad", "2026-02-29", "0000-01-01"} {
		t.Setenv("SUBSCRIPTION_LAUNCH_DATE", date)
		b := batch{docs: fs.Store, metrics: prometheus.NewRegistry()}
		if _, err := b.convwrite(); err == nil {
			t.Errorf("built convwrite with launch date %q", date)
		}
		if len(declaration((*batch).convwrite).Routes) == 0 {
			t.Fatal("declaration lost routes")
		}
	}
	t.Setenv("SUBSCRIPTION_LAUNCH_DATE", "")
	b := batch{mode: ModeReadOnly, docs: fs.Store, metrics: prometheus.NewRegistry()}
	if _, err := b.convwrite(); err != nil {
		t.Errorf("read-only process needs no launch date: %v", err)
	}
}

// An edit does not find a withdrawn conversation. As in Python, it checks the conversation alone.
func TestEditsDoNotFindAWithdrawnConversation(t *testing.T) {
	b := docstoretest.Open(t)
	s := livepoll.New(b.Store, nil, clock.System{}, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), func(string) (string, bool) { return "", false }, nil)
	kit := apitest.Open(t, convwrite.Actions(s), apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	at := time.Now().Add(-time.Hour)
	set := func(id string, fields map[string]any) {
		if _, err := b.Raw.Doc("users/owner/conversations/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	card := func(extra map[string]any) map[string]any {
		row := map[string]any{"id": "card", "status": "completed", "created_at": at, "started_at": at, "finished_at": at.Add(10 * time.Second), "structured": map[string]any{"title": "Heading"}}
		maps.Copy(row, extra)
		return row
	}
	patch := func(name string, want int) {
		t.Helper()
		req := httptest.NewRequestWithContext(t.Context(), "PATCH", "/v1/conversations/card/title?title=new", nil)
		req.Header.Set("Authorization", apitest.Bearer("owner"))
		resp := httptest.NewRecorder()
		kit.Handler().ServeHTTP(resp, req)
		if resp.Code != want {
			t.Errorf("%s: status %d, want %d", name, resp.Code, want)
		}
	}
	for name, tc := range map[string]struct {
		value any
		want  int
	}{"flag": {true, 404}, "time": {at, 404}, "unset": {false, 200}} {
		set("card", card(map[string]any{"v3_owner_deleted": tc.value}))
		patch(name, tc.want)
	}
}
