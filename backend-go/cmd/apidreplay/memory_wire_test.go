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
	return strings.HasPrefix(id, "speakers-") || strings.HasPrefix(id, "owner-recaps-") || strings.HasPrefix(id, "owner-people-")
}

func memoryCase(id string) bool {
	return ownerCase(id) || strings.HasPrefix(id, "memory-list-") || strings.HasPrefix(id, "memory-history-") || strings.HasPrefix(id, "memory-search-")
}

// The SDK's implicit emulator connection bypasses accounting. Keep the
// explicit loopback endpoint supplied to docstore.Open.
func memoryCosts(t *testing.T, id string, raw []byte) []docstore.Accounting {
	t.Helper()
	if !memoryCase(id) && !taskIntegrationCase(id) {
	}
	if !memoryCase(id) && !strings.HasPrefix(id, "synchttp-capture-") {
	}
	if !memoryCase(id) && !strings.HasPrefix(id, "synchttp-capture-") && !strings.HasPrefix(id, "synchttp-audio-") {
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
	if strings.HasPrefix(id, "synchttp-capture-upload-") {
		if control := intakeControl(t, raw); control != nil {
			reads.Add(int64(control.Then.Cost.Reads))
		}
	}
	t.Cleanup(func() {
		if ownerCase(id) && reads.Load() > int64(c.Then.Cost.Reads) {
			t.Errorf("Firestore reads exceed Python on %s", id)
		}
		if taskIntegrationCase(id) && reads.Load() > int64(c.Then.Cost.Reads) {
			t.Errorf("task integration reads exceed Python budget")
		}
		if strings.HasPrefix(id, "synchttp-capture-") {
		}
		if strings.HasPrefix(id, "synchttp-capture-") || strings.HasPrefix(id, "synchttp-audio-") {
			t.Logf("CAPTURE-READS %s Go=%d Python=%d", id, reads.Load(), c.Then.Cost.Reads)
			if reads.Load() > int64(c.Then.Cost.Reads) {
				t.Error("capture exceeded recorded Firestore reads")
			}
			return
		}
		t.Logf("MEMORY-READS %s Go=%d Python=%d", id, reads.Load(), c.Then.Cost.Reads)
	})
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
	if !memoryCase(id) && !taskIntegrationCase(id) {
		return
	}
	if taskIntegrationCase(id) {
		for h := range got.Header() {
			if _, ok := want.Headers[strings.ToLower(h)]; !ok && !strings.EqualFold(h, "Content-Length") {
				t.Errorf("unexpected response header %s", h)
			}
		}
	}
	for _, h := range []string{"cache-control", "retry-after", "x-omi-list-truncated", "x-omi-memory-next-cursor", "x-omi-knowledge-graph-state", "x-omi-memory-device-scope-supported", "x-omi-memory-default-delete-supported", "x-omi-memory-canonical-lifecycle-exposed", "x-ratelimit-limit", "x-ratelimit-remaining"} {
	}
	if !memoryCase(id) && !strings.HasPrefix(id, "synchttp-capture-") {
	}
	if !memoryCase(id) && !strings.HasPrefix(id, "synchttp-capture-") && !strings.HasPrefix(id, "synchttp-audio-") {
		return
	}
	headers := []string{"cache-control", "retry-after", "x-omi-list-truncated", "x-omi-memory-next-cursor", "x-omi-knowledge-graph-state", "x-omi-memory-device-scope-supported", "x-omi-memory-default-delete-supported", "x-omi-memory-canonical-lifecycle-exposed", "x-ratelimit-limit", "x-ratelimit-remaining"}
	if strings.HasPrefix(id, "synchttp-capture-") || strings.HasPrefix(id, "synchttp-audio-") {
		headers = nil
		for name := range got.Header() {
			h := strings.ToLower(name)
			switch h {
			case "content-length", "content-encoding", "vary", "date", "server", "connection", "transfer-encoding", "keep-alive":
				continue
			}
			headers = append(headers, h)
		}
	}
	for _, h := range headers {
		if _, expected := want.Headers[h]; !expected && len(got.Header().Values(h)) > 0 {
			t.Errorf("unexpected header %s", h)
		}
	}
	if want.Status == 204 {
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
	if id == "owner-people-people-foreignsample" {
		omitForeignLink(t, c.Then.Body)
		omitForeignLink(t, want.Body)
	}
	if strings.HasPrefix(id, "owner-recaps-") {
		omitRecapFields(c.Then.Body)
		omitRecapFields(want.Body)
	}
	if !same(t, in.mask(body), c.Then.Body) {
		t.Errorf("wire body\n  go: %s\n  python: %s", compact(t, in.mask(body)), compact(t, c.Then.Body))
	}
}
