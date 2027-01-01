package main

import (
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestRetiredEpisodeRoutes(t *testing.T) {
	t.Setenv("CONVERSATIONS_V3_FIRST_APP_BUILD", "100")
	uid := redistest.Unique(t, "retired-")
	b := &batch{docs: docstoretest.Open(t).Store, redis: redistest.Open(t, os.Getenv), metrics: prometheus.NewRegistry()}
	unit, err := b.compat()
	if err != nil {
		t.Fatal(err)
	}
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: b, ActivityHook: apitest.IgnoreActivity})
	for _, tc := range []struct {
		method, path, body string
		status             int
	}{
		{"GET", "/v1/episodes/by-conversation/c", "", 200},
		{"POST", "/v1/episodes/e/wrap-up", "{}", 404},
		{"PATCH", "/v1/episodes/e/assign-speaker", `{"selections":[{"conversation_id":"c","segment_ids":["s"]}]}`, 404},
	} {
		req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.body))
		req.Header.Set("Authorization", apitest.Bearer(uid))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Omi-App-Channel", "beta")
		req.Header.Set("X-App-Build", "100")
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		if w.Code != tc.status {
			t.Errorf("%s: %d %s", tc.path, w.Code, w.Body)
		}
	}
	families, err := b.metrics.Gather()
	if err != nil || len(families) != 1 || families[0].GetName() != "omi_episode_endpoint_calls_total" || len(families[0].Metric) != 3 {
		t.Fatalf("episode metrics: %v %v", families, err)
	}
	for _, metric := range families[0].Metric {
		labels := map[string]string{}
		for _, label := range metric.Label {
			labels[label.GetName()] = label.GetValue()
		}
		if labels["app_version"] != "v3_capable" || labels["app_channel"] != "beta" || !strings.Contains(labels["endpoint"], "{") || metric.GetCounter().GetValue() != 1 {
			t.Error(metric)
		}
	}
}
