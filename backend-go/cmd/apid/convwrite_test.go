package main

import (
	"context"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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
	kit := apitest.Open(t, unit, apitest.Deps{Fences: []apix.Fence{&b.episodeFence}, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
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
	kit := apitest.Open(t, unit, apitest.Deps{Fences: []apix.Fence{&b.episodeFence}, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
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
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() == "omi_episode_endpoint_calls_total" {
			if len(family.Metric) != 1 || family.Metric[0].GetCounter().GetValue() != 1 {
				t.Fatalf("episode metric: %v", family)
			}
			return
		}
	}
	t.Fatal("episode counter missing")
}

func TestConversationActionsOutsideProduction(t *testing.T) {
	paths, err := filepath.Glob("../../deploy/apid/routes/*.txt")
	if err != nil || len(paths) == 0 {
		t.Fatalf("production routes: %v", err)
	}
	excluded := []string{"convwrite", "searchtools"}
	units, err := registeredUnits().resolve(ModeFull, excluded)
	if err != nil {
		t.Fatal(err)
	}
	for _, unit := range units {
		for _, route := range unit.Declaration.Routes {
			excluded = append(excluded, route.Method+" "+route.Pattern)
		}
	}
	for _, file := range append(paths, "../../deploy/apid/values-prod.yaml", "../../deploy/apid/templates/apid.yaml") {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		for _, route := range excluded {
			if strings.Contains(string(raw), route) {
				t.Errorf("%s contains %s", file, route)
			}
		}
	}
}

func TestSummaryWakeReadsCommittedTitle(t *testing.T) {
	t.Setenv("OMI_ENV_STAGE", "dev")
	t.Setenv("OMI_RELIABILITY_EXPERIMENTS", "fast_end_feedback")
	db := docstoretest.Open(t)
	b := batch{docs: db.Store, redis: redistest.Open(t, os.Getenv)}
	uid := redistest.Unique(t, "uid-test-wait-")
	ref := db.Raw.Doc("users/" + uid + "/conversations/c")
	now := time.Now()
	row := map[string]any{"id": "c", "created_at": now, "started_at": now, "finished_at": now, "status": "completed", "v3_derived": true, "tile_state": "writing", "structured": map[string]any{"title": "First", "emoji": "A", "overview": "Initial", "category": "work"}}
	if _, err := ref.Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
	unit, err := b.convwrite()
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity})
	ctx, cancel := context.WithTimeout(t.Context(), 4*time.Second)
	defer cancel()
	req := httptest.NewRequestWithContext(ctx, "GET", "/v1/conversations/c/summary/wait", nil)
	req.Header.Set("Authorization", apitest.Bearer(uid))
	out := httptest.NewRecorder()
	done := make(chan struct{})
	go func() { defer close(done); kit.Handler().ServeHTTP(out, req) }()
	defer func() { cancel(); <-done }()
	channel := "dev:v3_summary_ready:" + uid
	for {
		n, e := b.redis.Do(ctx, "PUBLISH", channel, "unrelated")
		if e != nil {
			t.Fatal(e)
		}
		if n.Int > 0 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	row["tile_state"] = "done"
	row["structured"] = map[string]any{"title": "Revised", "emoji": "A", "overview": "Completed", "category": "work"}
	if _, err = ref.Set(ctx, row); err != nil {
		t.Fatal(err)
	}
	if _, err = b.redis.Do(ctx, "PUBLISH", channel, "c"); err != nil {
		t.Fatal(err)
	}
	<-done
	if out.Code != 200 || out.Header().Get("X-Omi-Summary-Wait") != "ready" || !strings.Contains(out.Body.String(), "Revised") {
		t.Fatalf("wait returned %d %s", out.Code, out.Body.String())
	}
}
