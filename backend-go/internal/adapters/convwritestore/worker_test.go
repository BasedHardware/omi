package convwritestore

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

func TestWorkerProjection(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			Owner        string `json:"owner"`
			Conversation string `json:"conversation"`
			Job          string `json:"job"`
			Revision     int64  `json:"revision"`
		}
		if r.Method != http.MethodPost || r.URL.Path != "/internal/finalization/status" || r.Header.Get("Authorization") != "Bearer local" || json.NewDecoder(r.Body).Decode(&body) != nil || body.Owner != "owner" || body.Conversation != "note" || body.Revision != 4 {
			t.Error("worker request")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		switch body.Job {
		case "ok":
			if _, err := fmt.Fprint(w, `{"status":"leased","attempt_count":1,"terminal_outcome":"unknown"}`); err != nil {
				t.Error(err)
			}
		case "bad":
			if _, err := fmt.Fprint(w, `{"status":"completed","attempt_count":-1,"terminal_outcome":"success"}`); err != nil {
				t.Error(err)
			}
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()
	client, err := httpx.New(server.URL, 1, time.Second, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	defer client.Close()
	for _, job := range []string{"ok", "bad", "missing"} {
		result := fetchStatus(t.Context(), client, "local", "owner", "note", job, 4)
		if job == "ok" {
			if result == nil || result.Status != "leased" || result.Attempts != 1 || result.Outcome != "unknown" {
				t.Errorf("projection %v", result)
			}
		} else if result != nil {
			t.Errorf("expected fallback for %s", job)
		}
	}
}
