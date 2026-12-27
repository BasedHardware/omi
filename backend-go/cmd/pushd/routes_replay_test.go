package main

import (
	"encoding/json"
	"log/slog"
	"net"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"testing/synctest"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// tools/replay/pusher.py consumes the ordered trace from go test -v.
func TestPusherRouteReplay(t *testing.T) {
	t.Parallel()
	synctest.Test(t, replayRoutes)
}

func replayRoutes(t *testing.T) {
	t.Helper()
	data, err := os.ReadFile("testdata/routes.json")
	if err != nil {
		t.Fatal(err)
	}
	var steps [][4]string
	if err = json.Unmarshal(data, &steps); err != nil {
		t.Fatal(err)
	}
	gold, err := os.ReadFile("testdata/routes_python.json")
	if err != nil {
		t.Fatal(err)
	}
	var expected []struct {
		Name     string `json:"name"`
		Status   int    `json:"status"`
		Body     string `json:"body"`
		Media    string `json:"media"`
		Length   int    `json:"length"`
		Draining bool   `json:"draining"`
	}
	if err = json.Unmarshal(gold, &expected); err != nil {
		t.Fatal(err)
	}
	if len(expected) != len(steps) || len(steps) == 0 {
		t.Fatal("empty route replay")
	}
	srv := newServer(testConfig(), newRecorder(pushd.Settings{}).sinks(), newMetrics(), slog.Default())
	handler := srv.routes(t.Context())
	for i, step := range steps {
		name, method, path, peer := step[0], step[1], step[2], step[3]
		req := httptest.NewRequestWithContext(t.Context(), method, path, nil)
		req.RemoteAddr = ""
		if peer != "" {
			req.RemoteAddr = net.JoinHostPort(peer, "1234")
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		want := expected[i]
		media := w.Header().Get("Content-Type")
		if media != want.Media || w.Body.Len() != want.Length {
			t.Fatalf("%s: got %q/%d bytes, want %q/%d", name, media, w.Body.Len(), want.Media, want.Length)
		}
		if want.Name != name || w.Code != want.Status || srv.draining.Load() != want.Draining || w.Body.String() != want.Body {
			t.Fatalf("%s: got %d %s, want %+v", name, w.Code, w.Body.String(), want)
		}
		row, err := json.Marshal(map[string]any{
			"name": name, "status": w.Code, "media": media, "length": w.Body.Len(), "body": w.Body.String(), "draining": srv.draining.Load(),
		})
		if err != nil {
			t.Fatal(err)
		}
		t.Logf("PUSHER %s", row)
	}
}

func responseJSON(t *testing.T, s string) string {
	t.Helper()
	if s == "" {
		return ""
	}
	// Preserve integer versus floating-point values in replies and stored fields.
	// Prometheus counters are doubles on both sides, even when Go encodes 1.0 as 1.
	var v map[string]any
	dec := json.NewDecoder(strings.NewReader(s))
	dec.UseNumber()
	if err := dec.Decode(&v); err != nil {
		t.Fatal(err)
	}
	if _, ok := v["metrics"]; ok {
		var counters struct {
			Metrics map[string]float64 `json:"metrics"`
		}
		if err := json.Unmarshal([]byte(s), &counters); err != nil {
			t.Fatal(err)
		}
		v["metrics"] = counters.Metrics
	}
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}
