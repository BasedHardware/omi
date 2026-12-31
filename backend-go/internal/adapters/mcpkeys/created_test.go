package mcpkeys

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestCaptureCreated(t *testing.T) {
	if CaptureCreated("", "disabled", "", "", "") != nil {
		t.Fatal("invalid MCP credential enabled capture")
	}
	events := make(chan map[string]any, 3)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var event map[string]any
		if r.URL.Path != "/capture/" || r.Method != http.MethodPost || json.NewDecoder(r.Body).Decode(&event) != nil {
			t.Error("invalid capture request")
		}
		events <- event
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer server.Close()
	capture := CaptureCreated(server.URL, "phc_test", "dev", "owner", "")
	for name, want := range map[string]string{"Comet (Omi app)": "perplexity", "private (Omi app)": "custom", "private": "manual_key"} {
		capture(t.Context(), apitest.CallForTest(t, "owner"), name)
		select {
		case event := <-events:
			props, ok := event["properties"].(map[string]any)
			if !ok || event["event"] != "MCP Key Created" || event["distinct_id"] != "owner" || props["agent"] != want || props["source_platform"] != "mcp" || props["internal"] != true || len(props) != 6 {
				t.Errorf("unexpected event: %v", event)
			}
		case <-time.After(3 * time.Second):
			t.Fatal("no event")
		}
	}
}
