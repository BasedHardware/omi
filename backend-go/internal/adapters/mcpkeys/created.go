package mcpkeys

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// CaptureCreated uses only the MCP capture credential. Drop telemetry under
// pressure or on transport failure without failing a committed issuance.
func CaptureCreated(host, token, stage, internal, tests string) func(context.Context, apix.Call, string) {
	token = strings.TrimSpace(token)
	if !strings.HasPrefix(token, "phc_") {
		return nil
	}
	client := &http.Client{Timeout: 2 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	slots := make(chan struct{}, 16)
	return func(ctx context.Context, c apix.Call, name string) {
		uid := c.Tenant()
		if uid == "" {
			return
		}
		props := map[string]any{"agent": agentForName(name), "source_platform": "mcp", "emitter": "server", "environment": stage,
			"test": uid == "omi-release-probe" || strings.HasPrefix(uid, "cfc_") || listed(tests, uid)}
		if listed(internal, uid) {
			props["internal"] = true
		}
		body, err := json.Marshal(map[string]any{"api_key": token, "event": "MCP Key Created", "distinct_id": uid, "properties": props})
		if err != nil {
			return
		}
		req, err := http.NewRequestWithContext(context.WithoutCancel(ctx), http.MethodPost, strings.TrimRight(host, "/")+"/capture/", bytes.NewReader(body))
		if err != nil {
			return
		}
		req.Header.Set("Content-Type", "application/json")
		sendCapture(client, slots, req)
	}
}

func sendCapture(client *http.Client, slots chan struct{}, req *http.Request) {
	select {
	case slots <- struct{}{}:
		go func() {
			defer func() { <-slots }()
			if resp, e := client.Do(req); e == nil {
				if err := resp.Body.Close(); err != nil {
					return
				}
			}
		}()
	default:
	}
}

func listed(raw, uid string) bool {
	for id := range strings.SplitSeq(raw, ",") {
		if strings.TrimSpace(id) == uid {
			return true
		}
	}
	return false
}
