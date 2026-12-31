package edgestore

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

func TestExperimentCapture(t *testing.T) {
	const id = "f358e598-ed71-5079-a9de-bcd6ca5d9df4" // uuid5(NAMESPACE_URL, "trial/owner")
	at := time.Date(2026, 12, 1, 2, 3, 4, 0, time.UTC)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Error(err)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if r.URL.Path != "/capture/" || r.Method != http.MethodPost || body["event"] != "$feature_flag_called" || body["distinct_id"] != "owner" || body["uuid"] != id || body["timestamp"] != at.Format(time.RFC3339) {
			t.Error("wrong exposure envelope")
		}
		props, ok := body["properties"].(map[string]any)
		if !ok || props["$insert_id"] != id || props["$feature_flag"] != "trial" || props["$feature_flag_response"] != "control" || props["$feature/trial"] != "control" || props["source_platform"] != "ios" || props["app_build"] != float64(7) {
			t.Error("wrong exposure properties")
		}
		if body["api_key"] != "accepted" {
			w.WriteHeader(http.StatusServiceUnavailable)
		}
	}))
	defer server.Close()
	client, err := httpx.New(server.URL, 0, time.Second, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	defer client.Close()
	events := ExperimentEvents{Client: client, Token: "refused"}
	record := map[string]any{"arm": "control", "assigned_at": at, "build": int64(7), "platform": "ios"}
	if events.Capture(t.Context(), "owner", "trial", record) {
		t.Fatal("failed capture accepted")
	}
	events.Token = "accepted"
	if !events.Capture(t.Context(), "owner", "trial", record) {
		t.Fatal("successful retry refused")
	}
}
