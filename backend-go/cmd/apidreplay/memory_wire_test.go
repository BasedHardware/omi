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
	return strings.HasPrefix(id, "memory-list-") || strings.HasPrefix(id, "memory-history-") || strings.HasPrefix(id, "memory-search-")
}

// The SDK's implicit emulator connection bypasses accounting. Keep the
// explicit loopback endpoint supplied to docstore.Open.
func memoryCosts(t *testing.T, id string, raw []byte) []docstore.Accounting {
	t.Helper()
	if !memoryCase(id) && !appCase(id) {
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
	t.Cleanup(func() {
		if appCase(id) {
			t.Logf("APP-READS %s Go=%d Python=%d", id, reads.Load(), c.Then.Cost.Reads)
			if reads.Load() > int64(c.Then.Cost.Reads) {
				t.Error("app read cost exceeds Python")
			}
			return
		}
		t.Logf("MEMORY-READS %s Go=%d Python=%d", id, reads.Load(), c.Then.Cost.Reads)
	})
	return []docstore.Accounting{{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		ReadEstimate: func(_ string, n int) {
			if strings.HasPrefix(id, "app-tasks-") {
				reads.Add(int64(n))
			}
		},
		Write: func(_, _, _ string) {},
	}}
}

// Cursor absence and number types get lost when checking only recorded
// headers and decoding both JSON responses through float64.
func checkMemoryWire(t *testing.T, id string, raw []byte, got *httptest.ResponseRecorder, want *outcome, in window) {
	t.Helper()
	if !memoryCase(id) && !appCase(id) {
		return
	}
	if appCase(id) {
		checkSummaryHeaders(t, got.Header(), want.Headers)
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

func appCase(id string) bool {
	for _, prefix := range []string{"app-installs-", "app-keys-", "app-notification-", "app-oauth-", "app-personas-", "app-reauthorize-", "app-removal-", "app-tasks-"} {
		if strings.HasPrefix(id, prefix) {
			return true
		}
	}
	return false
}
