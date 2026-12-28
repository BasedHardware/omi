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

func ownerCase(id string) bool {
	return strings.HasPrefix(id, "owner-recap-writes-") || strings.HasPrefix(id, "speakers-") || strings.HasPrefix(id, "owner-recaps-") || strings.HasPrefix(id, "owner-people-")
}

// removalChecks is what a removal route may read beyond Python: Go looks at the owner's
// deletion marker and account gate before each stored object (at most four in these cases),
// and at the gate again in the final write. Holding the erase gate reads the legal hold and
// the gate, then the gate again on release.
func removalChecks(id string) int {
	for _, prefix := range []string{"speakers-sample-", "speakers-delete-", "speakers-unexpand-"} {
		if strings.HasPrefix(id, prefix) {
			return 2*4 + 1 + 3
		}
	}
	return 0
}

func chatCase(id string) bool {
	return strings.HasPrefix(id, "chat-data-") || strings.HasPrefix(id, "messaging-proofs-") || strings.HasPrefix(id, "voice-inbox-")
}

func memoryCase(id string) bool {
	return strictCase(id) || chatCase(id) || ownerCase(id) || strings.HasPrefix(id, "convwrite-") || strings.HasPrefix(id, "memory-list-") || strings.HasPrefix(id, "memory-history-") || strings.HasPrefix(id, "memory-search-")
}

// The SDK's implicit emulator connection bypasses accounting. Keep the
// explicit loopback endpoint supplied to docstore.Open.
func memoryCosts(t *testing.T, c parityCase, raw []byte) []docstore.Accounting {
	t.Helper()
	id := c.ID
	support := supportCase(id) || strings.HasPrefix(id, "dream-cohort-syntax-")
	if !captureCase(id) && !memoryCase(id) && !appCase(id) && !taskCase(id) && !taskIntegrationCase(id) && !desktopCase(id) && !support {
		return nil
	}
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	wantWrites := c.Then.Cost.Writes
	if strings.HasPrefix(id, "convwrite-") && c.ExpectGo != nil {
		t.Fatal("conversation actions must match Python")
	}
	var reads, writes atomic.Int64
	if strings.HasPrefix(id, "synchttp-capture-upload-") {
		if control := intakeControl(t, raw); control != nil {
			reads.Add(int64(control.Then.Cost.Reads))
		}
	}
	budget := int64(c.Then.Cost.Reads + removalChecks(id))
	t.Cleanup(func() {
		if (support || appCase(id) || strings.HasPrefix(id, "convwrite-") || taskCase(id) || ownerCase(id) || chatCase(id) || taskIntegrationCase(id) || desktopCase(id)) && reads.Load() > budget {
			t.Errorf("read budget exceeded on %s: %d > %d", id, reads.Load(), budget)
		}
		if strings.HasPrefix(id, "convwrite-") && writes.Load() != int64(wantWrites) {
			t.Errorf("commit count mismatch: %d writes, want %d", writes.Load(), wantWrites)
		}
		if captureCase(id) {
			t.Logf("CAPTURE-READS %s Go=%d Python=%d", id, reads.Load(), c.Then.Cost.Reads)
			if reads.Load() > int64(c.Then.Cost.Reads) {
				t.Error("capture exceeded recorded Firestore reads")
			}
			return
		}
		if strictCase(id) && reads.Load() > int64(c.Then.Cost.Reads) {
			t.Errorf("Firestore reads exceed Python")
		}
		label := "MEMORY-READS"
		if support {
			label = "SUPPORT-READS"
		}
		t.Logf("%s %s Go=%d Python=%d", label, id, reads.Load(), c.Then.Cost.Reads)
	})
	return []docstore.Accounting{{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		ReadEstimate: func(_ string, n int) {
			if strings.HasPrefix(id, "app-tasks-") {
				reads.Add(int64(n))
			}
		},
		Write: func(_, _, _ string) { writes.Add(1) },
	}}
}

// Cursor absence and number types get lost when checking only recorded
// headers and decoding both JSON responses through float64.
func checkMemoryWire(t *testing.T, id string, raw []byte, got *httptest.ResponseRecorder, want *outcome, in window) {
	t.Helper()
	if !captureCase(id) && !memoryCase(id) && !appCase(id) && !taskCase(id) && !taskIntegrationCase(id) && !desktopCase(id) && !supportCase(id) {
		return
	}
	if appCase(id) {
		checkSummaryHeaders(t, got.Header(), want.Headers)
	}
	if strictCase(id) {
		for name, values := range got.Header() {
			key := strings.ToLower(name)
			if key != "content-length" && (len(values) != 1 || want.Headers[key] != values[0]) {
				t.Errorf("unexpected header %s", name)
			}
		}
	}
	if captureCase(id) {
		for name := range got.Header() {
			h := strings.ToLower(name)
			switch h {
			case "content-length", "content-encoding", "vary", "date", "server", "connection", "transfer-encoding", "keep-alive":
				continue
			}
			if _, expected := want.Headers[h]; !expected && len(got.Header().Values(h)) > 0 {
				t.Errorf("unexpected header %s", h)
			}
		}
	}
	if chatCase(id) {
		checkChatHeaders(t, got, want)
	}
	checkWireHeaders(t, id, got, want)
	if !supportCase(id) && want.Status == 204 {
		if got.Body.Len() != 0 {
			t.Error("expected empty 204 response")
		}
		return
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
	peopleReadEffects(t, id, want)
	expected := c.expected()
	if supportCase(id) {
		expected = c.Then
	}
	if id == "owner-people-people-foreignsample" {
		omitForeignLink(t, expected.Body)
		omitForeignLink(t, want.Body)
	}
	if strings.HasPrefix(id, "owner-recaps-") {
		omitRecapFields(expected.Body)
		omitRecapFields(want.Body)
	}
	if !same(t, in.mask(body), expected.Body) {
		t.Errorf("wire body\n  go: %s\n  expected: %s", compact(t, in.mask(body)), compact(t, expected.Body))
	}
}

func captureCase(id string) bool {
	return strings.HasPrefix(id, "synchttp-capture-") || strings.HasPrefix(id, "synchttp-audio-")
}

func strictCase(id string) bool {
	return strings.HasPrefix(id, "review-") || strings.HasPrefix(id, "conversation-entities-") || strings.HasPrefix(id, "developer-goals-") || strings.HasPrefix(id, "import-jobs-") || strings.HasPrefix(id, "entity-pages-") || strings.HasPrefix(id, "developer-keys-") || strings.HasPrefix(id, "searchtools-")
}

func checkWireHeaders(t *testing.T, id string, got *httptest.ResponseRecorder, want *outcome) {
	t.Helper()
	if taskIntegrationCase(id) {
		for h := range got.Header() {
			if _, ok := want.Headers[strings.ToLower(h)]; !ok && !strings.EqualFold(h, "Content-Length") {
				t.Errorf("unexpected response header %s", h)
			}
		}
	}
	headers := []string{"x-omi-retryable", "location", "cache-control", "retry-after", "x-omi-list-truncated", "x-omi-memory-next-cursor", "x-omi-knowledge-graph-state", "x-omi-memory-device-scope-supported", "x-omi-memory-default-delete-supported", "x-omi-memory-canonical-lifecycle-exposed", "x-ratelimit-limit", "x-ratelimit-remaining"}
	if !supportCase(id) {
		headers = append(headers, "x-omi-lock-reason")
	}
	for _, h := range headers {
		if _, expected := want.Headers[h]; !expected && len(got.Header().Values(h)) > 0 {
			t.Errorf("unexpected header %s", h)
		}
	}
}

func checkChatHeaders(t *testing.T, got *httptest.ResponseRecorder, want *outcome) {
	t.Helper()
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

func appCase(id string) bool {
	for _, prefix := range []string{"app-installs-", "app-keys-", "app-notification-", "app-oauth-", "app-personas-", "app-reauthorize-", "app-removal-", "app-tasks-"} {
		if strings.HasPrefix(id, prefix) {
			return true
		}
	}
	return false
}
