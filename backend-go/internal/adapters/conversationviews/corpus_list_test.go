package conversationviews

import (
	"bytes"
	"compress/gzip"
	"context"
	"encoding/base64"
	"encoding/json"
	"maps"
	"net/http"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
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
	replayCorpus(t, casesWhere(t, "conversations-read-*.json", listShape))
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
// cutoff Python certifies and creates on the read, a write (cutoff_missing); the deferred row
// Python enriches on a plain open (enrichment_owed, TestDetailOpenEnrichmentOwed).
var acceptedRefusals = map[string]string{
	"conversations-read-detail-poll-unprovable-utf16": reasonUnprovable,
	"conversations-read-detail-open-unprovable-utf16": reasonUnprovable,
	enrichmentOwedCase:                           reasonEnrichmentOwed,
	"conversations-read-scripts-unprovable":      reasonUnprovable,
	"conversations-read-home-cutoff-absent-auto": reasonCutoffMissing,
}

// enrichmentOwedCase is TestDetailOpenEnrichmentOwed's case, derived from a recorded one.
const enrichmentOwedCase = "conversations-read-detail-open-deferred-owed"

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

// redisKey is one key's state: its serialized value (DUMP) and remaining lifetime (PTTL).
type redisKey struct {
	dump string
	ttl  int64
}

// ownerKeys snapshots every Redis key that names the owner. Python's list and detail writes all
// name the owner (clbm:{uid}:..., the credits signal, the fsr caches), and other tests' keys
// never do, so a write by the read shows here even on a server other packages share.
func ownerKeys(t *testing.T, rc *redisx.Client, owner string) map[string]redisKey {
	t.Helper()
	keys := map[string]redisKey{}
	if owner == "" {
		t.Fatal("no owner in the request")
	}
	cursor := "0"
	for {
		page, err := rc.Do(t.Context(), "SCAN", cursor, "MATCH", "*"+owner+"*", "COUNT", "1000")
		if err != nil || len(page.Items) != 2 {
			t.Fatalf("SCAN: %v", err)
		}
		for _, key := range page.Items[1].Items {
			dump, err := rc.Do(t.Context(), "DUMP", key.Str)
			if err != nil {
				t.Fatal(err)
			}
			ttl, err := rc.Do(t.Context(), "PTTL", key.Str)
			if err != nil {
				t.Fatal(err)
			}
			keys[key.Str] = redisKey{dump.Str, ttl.Int}
		}
		if cursor = page.Items[0].Str; cursor == "0" {
			return keys
		}
	}
}

// keyChanges names a key the read created, deleted, rewrote or re-expired; "" when none.
func keyChanges(before, after map[string]redisKey) string {
	for key, now := range after {
		was, existed := before[key]
		switch {
		case !existed:
			return "created " + key
		case now.dump != was.dump:
			return "rewrote " + key
		case (was.ttl < 0) != (now.ttl < 0) || was.ttl >= 0 && now.ttl > was.ttl:
			return "re-expired " + key
		}
	}
	for key := range before {
		if _, kept := after[key]; !kept {
			return "deleted " + key
		}
	}
	return ""
}

// The no-write check bites: a bookmark-shaped write, a re-expiry and a delete of an owner's
// key each show, and reads (EXISTS, GET) do not.
func TestOwnerKeysSeeWrites(t *testing.T) {
	rc := redistest.Open(t, os.Getenv)
	owner := redistest.Unique(t, "uid-test-nowrite")
	marker := "conversations_v3:client_capable:" + owner
	seedRedis(t, rc, map[string]string{marker: "1"})
	before := ownerKeys(t, rc, owner)
	for _, read := range [][]string{{"EXISTS", marker}, {"GET", marker}} {
		if _, err := rc.Do(t.Context(), read...); err != nil {
			t.Fatal(err)
		}
	}
	if diff := keyChanges(before, ownerKeys(t, rc, owner)); diff != "" {
		t.Fatalf("a read counted as a write: %s", diff)
	}
	bookmark := "clbm:" + owner + ":scope"
	seedRedis(t, rc, map[string]string{bookmark: "pages"})
	if diff := keyChanges(before, ownerKeys(t, rc, owner)); diff != "created "+bookmark {
		t.Errorf("SET: %q", diff)
	}
	before = ownerKeys(t, rc, owner)
	for _, write := range [][]string{{"EXPIRE", marker, "900"}, {"DEL", bookmark}} {
		if _, err := rc.Do(t.Context(), write...); err != nil {
			t.Fatal(err)
		}
		after := ownerKeys(t, rc, owner)
		if diff := keyChanges(before, after); diff == "" {
			t.Errorf("%s went unseen", write[0])
		}
		before = after
	}
}

// withLever is c with conversation_list_cursor at pct and query name set to value.
func withLever(t *testing.T, c corpusCase, pct int, name, value string) corpusCase {
	t.Helper()
	levers := map[string]any{}
	if raw := c.Given.Env["FIRESTORE_READ_LEVERS"]; raw != "" {
		if err := json.Unmarshal([]byte(raw), &levers); err != nil {
			t.Fatal(err)
		}
	}
	levers["conversation_list_cursor"] = pct
	encoded, err := json.Marshal(levers)
	if err != nil {
		t.Fatal(err)
	}
	env := maps.Clone(c.Given.Env)
	env["FIRESTORE_READ_LEVERS"] = string(encoded)
	c.Given.Env = env
	c.When.Query = slices.DeleteFunc(slices.Clone(c.When.Query), func(kv [2]string) bool { return kv[0] == name })
	c.When.Query = append(c.When.Query, [2]string{name, value})
	return c
}

// cursor_enabled = indexed_home or strict_cursor or the lever (database/conversations.py:1575):
// the indexed arm mints its strict cursor with the lever at 0 as at 100, and the legacy read
// with the lever at 0 neither mints a cursor nor reads one it is sent.
func TestCursorLeverOff(t *testing.T) {
	cases := map[string]corpusCase{}
	for _, c := range casesWhere(t, "conversations-read-*.json", func(c corpusCase) bool {
		return c.ID == "conversations-read-home-indexed-auto" || c.ID == "conversations-read-capture-one"
	}) {
		cases[c.ID] = c
	}
	indexed, legacy := cases["conversations-read-home-indexed-auto"], cases["conversations-read-capture-one"]
	if indexed.ID == "" || legacy.ID == "" {
		t.Fatal("corpus cases missing")
	}
	now := clock.System{}.Now()
	window := [2]time.Time{now.Add(-time.Hour), now.Add(time.Hour)}
	same := func(a, b []byte) bool { return canonicalJSON(t, a, window) == canonicalJSON(t, b, window) }
	on := serveOnce(t, withLever(t, indexed, 100, "limit", "1"))
	off := serveOnce(t, withLever(t, indexed, 0, "limit", "1"))
	if on.status != 200 || on.header.Get("X-Omi-Next-Cursor") == "" || off.header.Get("X-Omi-Next-Cursor") == "" ||
		!same(on.body, off.body) || on.header.Get("X-Omi-Home-Page-Mode") != "indexed" {
		t.Errorf("indexed arm: lever 100 %d %v, lever 0 %d %v", on.status, on.header, off.status, off.header)
	}
	minted := serveOnce(t, withLever(t, legacy, 100, "limit", "1")).header.Get("X-Omi-Next-Cursor")
	first := serveOnce(t, withLever(t, legacy, 0, "limit", "1"))
	sent := serveOnce(t, withLever(t, withLever(t, legacy, 0, "limit", "1"), 0, "cursor", minted))
	if minted == "" || first.status != 200 || first.header.Get("X-Omi-Next-Cursor") != "" ||
		sent.status != 200 || !same(first.body, sent.body) || sent.header.Get("X-Omi-Next-Cursor") != "" {
		t.Errorf("legacy, lever 0: first %d %v; with a cursor %d %v", first.status, first.header, sent.status, sent.header)
	}
}

// serveOnce answers c in a subtest of its own: serveCase's metered store owns the emulator
// host setting for the test it runs in.
func serveOnce(t *testing.T, c corpusCase) corpusReply {
	t.Helper()
	var reply corpusReply
	t.Run(strconv.Itoa(len(c.When.Query)), func(t *testing.T) { reply = serveCase(t, c) })
	if reply.status == 0 {
		// serveCase skipped (no Firestore emulator or Redis): so does the caller.
		t.Skip("serveCase skipped")
	}
	return reply
}

// TestProductConversationReads compares the current Python responses for the app's
// Home and detail requests, including withheld sources and partial transcripts.
func TestProductConversationReads(t *testing.T) {
	data, err := os.ReadFile("testdata/product-reads.json.gz")
	if err != nil {
		t.Fatal(err)
	}
	r, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	var cases []corpusCase
	if err := json.NewDecoder(r).Decode(&cases); err != nil {
		t.Fatal(err)
	}
	if err := r.Close(); err != nil {
		t.Fatal(err)
	}
	for _, c := range cases {
		if c.When.Method != http.MethodGet || c.Then.Status == 0 {
			t.Fatalf("invalid recording %s", c.ID)
		}
	}
	t.Run("list", func(t *testing.T) {
		replayCorpus(t, slices.DeleteFunc(slices.Clone(cases), func(c corpusCase) bool { return !listShape(c) }))
	})
	t.Run("detail", func(t *testing.T) {
		replayCorpus(t, slices.DeleteFunc(cases, listShape))
	})
}
