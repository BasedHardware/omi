package main

import (
	"encoding/json"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// tools/replay/pusher.py consumes the ordered trace from go test -v.
func TestPusherRouteReplay(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/routes.json")
	if err != nil {
		t.Fatal(err)
	}
	var steps [][4]string
	if err := json.Unmarshal(data, &steps); err != nil {
		t.Fatal(err)
	}
	if len(steps) == 0 {
		t.Fatal("empty route replay")
	}
	srv := newServer(testConfig(), newRecorder(pushd.Settings{}).sinks(), newMetrics(), slog.Default())
	handler := srv.routes(t.Context())
	for _, step := range steps {
		name, method, path, peer := step[0], step[1], step[2], step[3]
		req := httptest.NewRequestWithContext(t.Context(), method, path, nil)
		req.RemoteAddr = ""
		if peer != "" {
			req.RemoteAddr = net.JoinHostPort(peer, "1234")
		}
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, req)
		switch w.Code {
		case http.StatusOK, http.StatusForbidden, http.StatusServiceUnavailable:
			// The Python runner checks the exact status and body for each step.
		default:
			t.Fatalf("%s: unexpected HTTP status %d", name, w.Code)
		}
		row, err := json.Marshal(map[string]any{
			"name": name, "status": w.Code, "body": w.Body.String(), "draining": srv.draining.Load(),
		})
		if err != nil {
			t.Fatal(err)
		}
		t.Logf("PUSHER %s", row)
	}
}
