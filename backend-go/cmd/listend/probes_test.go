package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

func TestProbeRoutesDuringDrain(t *testing.T) {
	t.Parallel()
	s, registry, err := newServer(config{}, make(chan struct{}))
	if err != nil {
		t.Fatal(err)
	}
	handler := s.routes(registry)
	check := func(path string, want int) {
		t.Helper()
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil))
		if rec.Code != want {
			t.Errorf("GET %s = %d, want %d", path, rec.Code, want)
		}
	}
	check("/healthz", http.StatusOK)
	check("/readyz", http.StatusOK)
	check("/livez", http.StatusOK)
	check("/metrics", http.StatusOK)
	metrics := httptest.NewRecorder()
	handler.ServeHTTP(metrics, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/metrics", nil))
	for _, label := range []string{"edge", "cohort", "edge_refused"} {
		if !strings.Contains(metrics.Body.String(), `omi_listend_active_sessions{admission="`+label+`"} 0`+"\n") {
			t.Errorf("missing idle session gauge for %s", label)
		}
	}
	s.startDrain()
	check("/healthz", http.StatusOK)
	check("/readyz", http.StatusServiceUnavailable)
	check("/livez", http.StatusOK)
}

func TestCloudLogger(t *testing.T) {
	t.Parallel()
	var buf bytes.Buffer
	cloudLogger(&buf).Warn("draining", "active", 3)
	var entry map[string]any
	if err := json.Unmarshal(buf.Bytes(), &entry); err != nil {
		t.Fatal(err)
	}
	if entry["severity"] != "WARNING" || entry["message"] != "draining" || entry["active"] != float64(3) || entry["level"] != nil || entry["msg"] != nil {
		t.Fatal(entry)
	}
}

func TestRelayChartProbesAndGrace(t *testing.T) {
	t.Parallel()
	chart, err := os.ReadFile("../../deploy/listend/templates/listend.yaml")
	if err != nil {
		t.Fatal(err)
	}
	flat := strings.Join(strings.Fields(string(chart)), " ")
	for _, setting := range []string{"readinessProbe: httpGet: {path: /readyz,", "livenessProbe: httpGet: {path: /healthz,", "terminationGracePeriodSeconds: 120", "preStop: sleep: {seconds: 2}"} {
		if !strings.Contains(flat, setting) {
			t.Errorf("missing %s", setting)
		}
	}
	const preStop = 2 * time.Second
	if preStop+drainDelay+max(drainJitter, httpDrainTimeout) >= 120*time.Second {
		t.Fatal("no headroom for session cleanup")
	}
}
