package apidreplay

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func memoryCase(id string) bool {
	if strings.HasPrefix(id, "chat-data-") || strings.HasPrefix(id, "messaging-proofs-") || strings.HasPrefix(id, "voice-inbox-") {
		return true
	}
	return strings.HasPrefix(id, "memory-list-") || strings.HasPrefix(id, "memory-history-") || strings.HasPrefix(id, "memory-search-")
}

// The SDK's implicit emulator connection bypasses accounting. Keep the
// explicit loopback endpoint supplied to docstore.Open.
func memoryCosts(t *testing.T, id string, raw []byte) []docstore.Accounting {
	t.Helper()
	if !memoryCase(id) {
		return nil
	}
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	var c struct {
		Then struct {
			Cost struct {
				Reads int `json:"firestore_reads"`
			} `json:"cost"`
		} `json:"then"`
	}
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	var reads atomic.Int64
	if strings.HasPrefix(id, "chat-data-") || strings.HasPrefix(id, "messaging-proofs-") || strings.HasPrefix(id, "voice-inbox-") {
		t.Cleanup(func() {
			if n := reads.Load(); n > int64(c.Then.Cost.Reads) {
				t.Errorf("Firestore reads %d exceed Python %d", n, c.Then.Cost.Reads)
			}
		})
	}
	t.Cleanup(func() { t.Logf("MEMORY-READS %s Go=%d Python=%d", id, reads.Load(), c.Then.Cost.Reads) })
	return []docstore.Accounting{{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) {},
	}}
}

// Cursor absence and number types get lost when checking only recorded
// headers and decoding both JSON responses through float64.
func checkMemoryWire(t *testing.T, id string, raw []byte, got *httptest.ResponseRecorder, want *outcome, in window) {
	t.Helper()
	if !memoryCase(id) {
		return
	}
	if strings.HasPrefix(id, "chat-data-") || strings.HasPrefix(id, "messaging-proofs-") || strings.HasPrefix(id, "voice-inbox-") {
		for name, values := range got.Header() {
			key := strings.ToLower(name)
			switch key {
			case "content-length", "content-encoding", "vary", "date", "server", "connection", "transfer-encoding", "keep-alive":
				continue // TRANSPORT_HEADERS in parity/port_goldens/app.py
			}
			if value, ok := want.Headers[key]; !ok || strings.Join(values, ", ") != value {
				t.Errorf("unexpected response header %s: %q", name, values)
			}
		}
	}
	for _, h := range []string{"cache-control", "retry-after", "x-omi-list-truncated", "x-omi-memory-next-cursor", "x-omi-knowledge-graph-state", "x-omi-memory-device-scope-supported", "x-omi-memory-default-delete-supported", "x-omi-memory-canonical-lifecycle-exposed", "x-ratelimit-limit", "x-ratelimit-remaining"} {
		if _, expected := want.Headers[h]; !expected && len(got.Header().Values(h)) > 0 {
			t.Errorf("unexpected header %s", h)
		}
	}
	if !strings.Contains(want.Headers["content-type"], "json") {
		return
	}
	var c parityCase
	python := json.NewDecoder(bytes.NewReader(raw))
	python.UseNumber()
	if err := python.Decode(&c); err != nil {
		t.Fatal(err)
	}
	goBody := json.NewDecoder(bytes.NewReader(got.Body.Bytes()))
	goBody.UseNumber()
	var body any
	if err := goBody.Decode(&body); err != nil {
		t.Fatal(err)
	}
	if !same(t, in.mask(body), c.Then.Body) {
		t.Errorf("wire body\n  go: %s\n  python: %s", compact(t, in.mask(body)), compact(t, c.Then.Body))
	}
}
