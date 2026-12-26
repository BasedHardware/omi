package apidreplay

import (
	"bytes"
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"
)

func captureOwner(path string) string {
	// Signatures and committed object paths bind these fixture owners byte for byte.
	fixedOwner := map[string]string{"/v1/mobile/device-diagnostics": "uid-test-device", "/v2/sync-capture-manifest": "uid-test-manifest", "/v2/capture-receipts": "uid-test-receipt", "/v2/capture-receipts/upload": "uid-test-receipt"}
	if strings.HasPrefix(path, "/v1/sync/audio/") {
		fixedOwner[path] = "uid-test-playback"
	}
	if strings.HasPrefix(path, "/v2/sync-local-files/held-audio/") {
		fixedOwner[path] = "uid-test-held"
	}
	return fixedOwner[path]
}

func exactJSON(t *testing.T, plain []byte) any {
	t.Helper()
	if !json.Valid(plain) {
		t.Fatal("invalid JSON")
	}
	decoder := json.NewDecoder(bytes.NewReader(plain))
	decoder.UseNumber()
	var v any
	if err := decoder.Decode(&v); err != nil {
		t.Fatal(err)
	}
	return v
}

// Decode the recorded body separately so integer and floating tokens survive
// without changing the decoded maps used by other units' comparisons.
func captureBody(t *testing.T, raw []byte) any {
	t.Helper()
	type answer struct {
		Body json.RawMessage `json:"body"`
	}
	var recorded struct {
		Then     answer  `json:"then"`
		Expected *answer `json:"expect_go"`
	}
	if err := json.Unmarshal(raw, &recorded); err != nil {
		t.Fatal(err)
	}
	if recorded.Expected != nil {
		return exactJSON(t, recorded.Expected.Body)
	}
	return exactJSON(t, recorded.Then.Body)
}

// captureRedis aligns the tokens and intake bookkeeping that a capture upload writes.
func captureRedis(t *testing.T, path, uid string, got *httptest.ResponseRecorder, changes, want map[string]any) {
	t.Helper()
	if path == "/v2/sync-local-files/held-audio/commit" {
		for _, state := range []map[string]any{changes, want} {
			if v := asObject(state["people_stats:v1:"+uid+":generation"]); len(v) != 0 {
				v["value"] = localToken(t, v["value"])
			}
		}
	}
	if path == "/v2/capture-receipts/upload" && got.Header().Get("X-Test-Intake") == "standby" {
		for k, v := range intakeControl(t).RedisChanged {
			if _, exists := changes[k]; exists {
				t.Fatalf("duplicate intake write to %s", k)
			}
			changes[k] = v
		}
	}
}
