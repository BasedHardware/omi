package main

import (
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestLiveWithoutListSelection(t *testing.T) {
	t.Setenv("CONVERSATIONS_V3", "on")
	t.Setenv("CONVERSATIONS_V3_STAGE", "all")
	t.Setenv("OMI_RELIABILITY_EXPERIMENTS", "instant_live_text")
	db := docstoretest.Open(t)
	b := batch{docs: db.Store, redis: redistest.Open(t, os.Getenv)}
	uid := redistest.Unique(t, "uid-test-live-")
	now := time.Now()
	const device = "ios_01234567"
	_, err := db.Raw.Doc("users/"+uid+"/conversations/card").Set(t.Context(), map[string]any{
		"v3_derived": true, "status": "in_progress", "tile_state": "live", "created_at": now, "started_at": now, "finished_at": now,
		"structured": map[string]any{"title": "One"}, "v3_capture_device_id": device,
	})
	if err != nil {
		t.Fatal(err)
	}
	unit, err := b.convwrite()
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
	req := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/conversations/live", nil)
	req.Header.Set("Authorization", apitest.Bearer(uid))
	out := httptest.NewRecorder()
	kit.Handler().ServeHTTP(out, req)
	if out.Code != 200 || !strings.Contains(out.Body.String(), device) {
		t.Fatalf("live %d %s", out.Code, out.Body.String())
	}
	if _, err = b.redis.Do(t.Context(), "DEL", "conversations_v3:client_capable:"+uid); err != nil {
		t.Fatal(err)
	}
}

func TestEpisodeBuildBuckets(t *testing.T) {
	for build, want := range map[string]string{"": "unknown", "0": "unknown", "1.2": "unknown", "33": "pre_v3", "34": "v3_capable", "35": "v3_capable"} {
		if got := buildBucket(build, "34"); got != want {
			t.Errorf("build %q: got %q, want %q", build, got, want)
		}
	}
}

func TestBetaEpisodeUpdatesLiveAdmission(t *testing.T) {
	t.Setenv("CONVERSATIONS_V3", "on")
	t.Setenv("CONVERSATIONS_V3_STAGE", "beta")
	t.Setenv("CONVERSATIONS_V3_FIRST_APP_BUILD", "2")
	t.Setenv("CONVERSATIONS_V3_UID_ALLOWLIST", "")
	db := docstoretest.Open(t)
	b := batch{docs: db.Store, redis: redistest.Open(t, os.Getenv), metrics: prometheus.NewRegistry()}
	uid := redistest.Unique(t, "uid-test-beta-")
	unit, err := b.convwrite()
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
	for _, step := range []struct{ path, channel, want string }{
		{"/v1/conversations/live", "store", `"v3":false`},
		{"/v1/episodes/live", "beta", `"enabled":false`},
		{"/v1/conversations/live", "store", `"v3":true`},
	} {
		req := httptest.NewRequestWithContext(t.Context(), "GET", step.path, nil)
		req.Header.Set("Authorization", apitest.Bearer(uid))
		req.Header.Set("X-Omi-App-Channel", step.channel)
		req.Header.Set("X-App-Build", "3")
		out := httptest.NewRecorder()
		kit.Handler().ServeHTTP(out, req)
		if out.Code != 200 || !strings.Contains(out.Body.String(), step.want) {
			t.Fatalf("%s: %d %s", step.path, out.Code, out.Body.String())
		}
	}
	if _, err = b.redis.Do(t.Context(), "DEL", "episodes:client_seen:"+uid, "conversations_v3:client_capable:"+uid); err != nil {
		t.Fatal(err)
	}
	families, err := b.metrics.Gather()
	if err != nil || len(families) != 1 || families[0].GetName() != "omi_episode_endpoint_calls_total" || families[0].Metric[0].GetCounter().GetValue() != 1 {
		t.Fatalf("episode metric: %v %v", families, err)
	}
}
