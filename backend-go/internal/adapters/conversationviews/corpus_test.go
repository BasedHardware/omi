package conversationviews

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const (
	corpusDir = "../../../parity/corpus/conversations-read"
	// corpusSecret is backend/testing/e2e/conftest.py's synthetic ENCRYPTION_SECRET, which the
	// recorder ran with: it sealed the enhanced rows and signed Python's cursors.
	corpusSecret = "test-encryption-secret-for-e2e-testing-32chars!"
)

// corpusCase is the part of a recorded parity-case/v1 file the replay reads.
type corpusCase struct {
	ID    string `json:"id"`
	Given struct {
		Clock     string            `json:"clock"`
		Env       map[string]string `json:"env"`
		Firestore map[string]struct {
			Fields map[string]json.RawMessage `json:"fields"`
		} `json:"firestore"`
	} `json:"given"`
	When struct {
		Method  string      `json:"method"`
		Path    string      `json:"path"`
		Query   [][2]string `json:"query"`
		Headers [][2]string `json:"headers"`
	} `json:"when"`
	Then struct {
		Status  int               `json:"status"`
		Headers map[string]string `json:"headers"`
		Body    json.RawMessage   `json:"body"`
		Cost    struct {
			FirestoreReads int `json:"firestore_reads"`
		} `json:"cost"`
	} `json:"then"`
	Normalize []string `json:"normalize"`
}

func loadCases(t *testing.T, pattern string) []corpusCase {
	t.Helper()
	files, err := filepath.Glob(filepath.Join(corpusDir, pattern))
	if err != nil || len(files) == 0 {
		t.Fatalf("no corpus cases %s in %s: %v", pattern, corpusDir, err)
	}
	sort.Strings(files)
	cases := make([]corpusCase, 0, len(files))
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var c corpusCase
		if err := json.Unmarshal(raw, &c); err != nil {
			t.Fatalf("%s: %v", file, err)
		}
		cases = append(cases, c)
	}
	return cases
}

// meteredStore opens the bench's project through docstore's production accounting
// interceptors, which count every read Firestore bills: each document returned, one for a
// lookup that finds none and one for a query that returns none. An explicit emulator endpoint
// keeps the interceptors (docstore batch_read_test.go).
func meteredStore(t *testing.T, b docstoretest.Bench) (*docstore.Store, *int) {
	t.Helper()
	host := os.Getenv(docstoretest.HostEnv)
	if host == "" {
		t.Fatal("the corpus replay runs only on the Firestore emulator")
	}
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(b.Raw.Doc("users/owner").Path, "/")[1]
	reads := new(int)
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { *reads += n },
		Write:   func(string, string, string) { t.Error("the corpus replay wrote to Firestore") },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	return store, reads
}

func hasKey(env map[string]string, key string) bool {
	_, set := env[key]
	return set
}

// markerGate is apid's deletion gate (cmd/apid batch.Status) over the emulator.
type markerGate struct{ docs *docstore.Store }

func (g markerGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	marker, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: marker != nil, Status: marker["wipe_status"]}, err
}

// replay is one case answered by the Go handler, and the reads Go billed for it.
type corpusReply struct {
	status int
	header http.Header
	body   []byte
	reads  int
}

func corpusCursorLever(env map[string]string) bool {
	var levers map[string]any
	return json.Unmarshal([]byte(env["FIRESTORE_READ_LEVERS"]), &levers) == nil && levers["conversation_list_cursor"] == float64(100)
}

// serveCase seeds a case's given.firestore in a project of its own and answers its request
// with the Go unit, counting every read Firestore bills for it.
func serveCase(t *testing.T, c corpusCase) corpusReply {
	t.Helper()
	bench := docstoretest.Open(t) // skips without FIRESTORE_EMULATOR_HOST; never a real project
	for path, doc := range c.Given.Firestore {
		fields := make(map[string]any, len(doc.Fields))
		for name, raw := range doc.Fields {
			value, err := readmodeltest.DecodeValue(raw)
			if err != nil {
				t.Fatalf("%s: %s.%s: %v", c.ID, path, name, err)
			}
			fields[name] = value
		}
		if _, err := bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
			t.Fatalf("%s: seed %s: %v", c.ID, path, err)
		}
	}
	at, err := time.Parse(time.RFC3339, c.Given.Clock)
	if err != nil {
		t.Fatalf("%s: clock: %v", c.ID, err)
	}
	clk := clock.Fixed{T: at}
	metrics, err := NewReadMetrics(prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	docs, reads := meteredStore(t, bench)
	home := readmodel.HomeConfig{}
	for _, key := range homeproject.ConfigKeys() {
		if value, set := c.Given.Env[key]; set {
			home[key] = value
		}
	}
	store := New(docs, crypt.New(corpusSecret)).WithList(ListConfig{
		Cursor: pagecursor.New([]byte(corpusSecret), time.Hour), CursorEnabled: corpusCursorLever(c.Given.Env),
		MaxDocuments: 25_000, ReadBudget: 24 * time.Second, Home: home, Zones: rowfacts.NewZoneCache(16),
		LiveRecapCohort: c.Given.Env["CONVERSATIONS_V3_LIVE_RECAP_COHORT"],
		LiveRecapSet:    hasKey(c.Given.Env, "CONVERSATIONS_V3_LIVE_RECAP_COHORT"),
	}, clk, metrics)
	kit, err := apitest.Mount(conversations.Unit(store, clk), apitest.Deps{
		Gate: markerGate{docs}, Limiter: apitest.Unlimited{}, Clock: clk,
	})
	if err != nil {
		t.Fatal(err)
	}
	query := url.Values{}
	for _, pair := range c.When.Query {
		query.Add(pair[0], pair[1])
	}
	req := httptest.NewRequestWithContext(t.Context(), c.When.Method, c.When.Path+"?"+query.Encode(), nil)
	for _, pair := range c.When.Headers {
		req.Header.Add(pair[0], pair[1])
	}
	res := httptest.NewRecorder()
	kit.Handler().ServeHTTP(res, req)
	return corpusReply{status: res.Code, header: res.Header(), body: res.Body.Bytes(), reads: *reads}
}

// canonical is a JSON body with object keys sorted and numbers kept as written. A store update
// time Go wrote inside the replay window reads as the recorder's <server-timestamp> mask.
func canonicalJSON(t *testing.T, raw []byte, window [2]time.Time) string {
	t.Helper()
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var v any
	if err := d.Decode(&v); err != nil {
		return "unparsable: " + string(raw)
	}
	v = maskStamps(v, window)
	out, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(out)
}

func maskStamps(v any, window [2]time.Time) any {
	switch x := v.(type) {
	case map[string]any:
		for key, item := range x {
			if s, ok := item.(string); ok && key == "updated_at" {
				if at, err := time.Parse(time.RFC3339Nano, s); err == nil && !at.Before(window[0]) && !at.After(window[1]) {
					x[key] = readmodeltest.ServerTimestamp
					continue
				}
			}
			x[key] = maskStamps(item, window)
		}
	case []any:
		for i := range x {
			x[i] = maskStamps(x[i], window)
		}
	}
	return v
}

// mismatch compares Go's answer with Python's recorded one: the status, every header Python
// sent, no X-Omi or Retry-After header Python did not send, and the canonical body.
func corpusMismatch(t *testing.T, c corpusCase, got corpusReply, window [2]time.Time) string {
	t.Helper()
	var diffs []string
	if got.status != c.Then.Status {
		diffs = append(diffs, "status")
	}
	for name, want := range c.Then.Headers {
		if have := got.header.Get(name); have != want {
			diffs = append(diffs, "header "+name+": "+have)
		}
	}
	for name := range got.header {
		lower := strings.ToLower(name)
		if _, recorded := c.Then.Headers[lower]; !recorded && (strings.HasPrefix(lower, "x-omi-") || lower == "retry-after") {
			diffs = append(diffs, "extra header "+lower)
		}
	}
	// The recorder keeps a body that is not JSON as {"$text": body}.
	var text struct {
		Text *string `json:"$text"`
	}
	if json.Unmarshal(c.Then.Body, &text) == nil && text.Text != nil {
		if *text.Text != string(got.body) {
			diffs = append(diffs, "text body\n  want "+*text.Text+"\n  have "+string(got.body))
		}
	} else if want, have := canonicalJSON(t, c.Then.Body, window), canonicalJSON(t, got.body, window); want != have {
		diffs = append(diffs, "body\n  want "+want+"\n  have "+have)
	}
	return strings.Join(diffs, "; ")
}

// replayCorpus replays every recorded case matching pattern against the Go handler on the
// Firestore emulator. Score 1.00 is every case equal. Go never bills more reads than Python's
// recorded cost; the log carries both.
func replayCorpus(t *testing.T, pattern string, want int) {
	t.Helper()
	cases := loadCases(t, pattern)
	if len(cases) != want {
		t.Fatalf("%d cases %s, want %d", len(cases), pattern, want)
	}
	pass := 0
	table := []string{"| case | status | Python reads | Go reads |", "| --- | ---: | ---: | ---: |"}
	for _, c := range cases {
		t.Run(strings.TrimPrefix(c.ID, "conversations-read-"), func(t *testing.T) {
			start := clock.System{}.Now().Add(-time.Second)
			got := serveCase(t, c)
			window := [2]time.Time{start, clock.System{}.Now().Add(time.Second)}
			if diff := corpusMismatch(t, c, got, window); diff != "" {
				t.Errorf("%s", diff)
			} else {
				pass++
			}
			table = append(table, "| "+strings.TrimPrefix(c.ID, "conversations-read-")+" | "+strconv.Itoa(c.Then.Status)+" | "+
				strconv.Itoa(c.Then.Cost.FirestoreReads)+" | "+strconv.Itoa(got.reads)+" |")
			if got.reads > c.Then.Cost.FirestoreReads {
				t.Errorf("Go billed %d reads, Python %d", got.reads, c.Then.Cost.FirestoreReads)
			}
		})
	}
	t.Logf("corpus score %d/%d\n%s", pass, len(cases), strings.Join(table, "\n"))
}

// TestCorpusCapturePoll replays every recorded capture-poll case (conversations-read-capture-*).
func TestCorpusCapturePoll(t *testing.T) {
	replayCorpus(t, "conversations-read-capture-*.json", 15)
}

// TestCorpusDetail replays every recorded detail case: the status polls
// (conversations-read-detail-poll-*) and the source-constrained reads (detail-source-*).
func TestCorpusDetail(t *testing.T) {
	replayCorpus(t, "conversations-read-detail-*.json", 27)
}
