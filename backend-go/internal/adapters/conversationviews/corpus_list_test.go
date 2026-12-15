package conversationviews

import (
	"bytes"
	"compress/gzip"
	"context"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// seedRedis sets the case's Redis strings, deleted again when the case ends: cases share one
// server and some share an owner.
func seedRedis(t *testing.T, rc *redisx.Client, keys map[string]string) {
	t.Helper()
	for key, value := range keys {
		if _, err := rc.Do(t.Context(), "SET", key, value); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			if _, err := rc.Do(context.Background(), "DEL", key); err != nil {
				t.Log(err)
			}
		})
	}
}

// unpackSeed decodes given.firestore_packed: gzip+base64 of a path → document JSON map.
func unpackSeed(t *testing.T, id, encoding, data string) map[string]corpusDoc {
	t.Helper()
	if encoding != "gzip+base64" {
		t.Fatalf("%s: firestore_packed encoding %q", id, encoding)
	}
	zipped, err := base64.StdEncoding.DecodeString(data)
	if err != nil {
		t.Fatalf("%s: firestore_packed: %v", id, err)
	}
	zr, err := gzip.NewReader(bytes.NewReader(zipped))
	if err != nil {
		t.Fatalf("%s: firestore_packed: %v", id, err)
	}
	var docs map[string]corpusDoc
	if err := json.NewDecoder(zr).Decode(&docs); err != nil {
		t.Fatalf("%s: firestore_packed: %v", id, err)
	}
	return docs
}

// listShape is a list case Go serves: any GET /v1/conversations but the capture poll, which
// TestCorpusCapturePoll replays.
func listShape(c corpusCase) bool {
	return c.When.Path == "/v1/conversations" && !strings.HasPrefix(c.ID, "conversations-read-capture-")
}

// TestCorpusList replays every other recorded list case through the handler: Home in every
// mode, cursor pages, the scripts list and the archive, as Python answered each.
func TestCorpusList(t *testing.T) {
	replayCorpus(t, casesWhere(t, "conversations-read-*.json", listShape), false)
}

// corpusMaxDocuments and corpusReadBudget are cmd/apid's OMI_LIST_READ_MAX_DOCUMENTS and
// OMI_LIST_READ_BUDGET_SECONDS for the case's environment.
func corpusMaxDocuments(env map[string]string) int {
	if n, err := strconv.Atoi(strings.TrimSpace(env["OMI_LIST_READ_MAX_DOCUMENTS"])); err == nil && n > 0 {
		return n
	}
	return 25_000
}

func corpusReadBudget(env map[string]string) time.Duration {
	if v, err := strconv.ParseFloat(strings.TrimSpace(env["OMI_LIST_READ_BUDGET_SECONDS"]), 64); err == nil {
		return time.Duration(min(24, max(0, v)) * float64(time.Second))
	}
	return 24 * time.Second
}

// acceptedRefusals are recorded rows Python serves that Go refuses by design, each for one
// named, counted reason: a UTF-16 multipart part Python's json.loads transcodes and Go does not
// (unprovable); the list's batch-job admission read, not ported (admission_unread); a Home
// cutoff Python certifies and creates on the read, a write (cutoff_missing).
var acceptedRefusals = map[string]string{
	"conversations-read-detail-poll-unprovable-utf16": reasonUnprovable,
	"conversations-read-scripts-unprovable":           reasonUnprovable,
	"conversations-read-home-admissions-dev":          reasonAdmissionUnread,
	"conversations-read-home-cutoff-absent-auto":      reasonCutoffMissing,
}

// stays are the accepted refusals that keep the request on Python (conversations.ErrUnsupported):
// a 503 without Retry-After.
var stays = map[string]bool{reasonCutoffMissing: true}

// acceptedRefusal checks a pinned row's answer: the counted 503, never a body or another reason.
func acceptedRefusal(c corpusCase, got corpusReply) (string, bool) {
	reason, ok := acceptedRefusals[c.ID]
	if !ok || c.Then.Status != http.StatusOK {
		return "", false
	}
	if got.status != http.StatusServiceUnavailable || got.refused != reason {
		return "want the counted refusal " + reason + ", got status " + strconv.Itoa(got.status) + " " + got.refused, true
	}
	return "", true
}
