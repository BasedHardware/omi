package main

import (
	"net/http/httptest"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestRecordingActions(t *testing.T) {
	b := docstoretest.Open(t)
	s := livepoll.New(b.Store, nil, clock.System{}, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), func(string) (string, bool) { return "", false })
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
}
