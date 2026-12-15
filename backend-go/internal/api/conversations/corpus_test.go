package conversations_test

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

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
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

// tally counts the documents Firestore bills for each Source read: every returned document,
// and one read for a query or lookup that returns none.
type tally struct {
	readmodel.Source
	reads *int
}

func (s tally) Window(q readmodel.Query) ([]readmodel.Stored, error) {
	rows, err := s.Source.Window(q)
	*s.reads += max(1, len(rows))
	return rows, err
}

func (s tally) Hydrate(ids, fields []string) (map[string]readmodel.Stored, error) {
	*s.reads += len(ids)
	return s.Source.Hydrate(ids, fields)
}

func (s tally) Get(id string) (readmodel.Stored, bool, error) {
	*s.reads++
	return s.Source.Get(id)
}

func (s tally) Tombstoned(id string) (bool, error) {
	*s.reads++
	return s.Source.Tombstoned(id)
}

func (s tally) Photos(id string) ([]any, error) {
	photos, err := s.Source.Photos(id)
	*s.reads += max(1, len(photos))
	return photos, err
}

func (s tally) Subscription(now time.Time) (bool, bool, error) {
	*s.reads++
	return s.Source.Subscription(now)
}

// markerGate is apid's deletion gate (cmd/apid batch.Status) over the emulator, counting reads.
type markerGate struct {
	docs  *docstore.Store
	reads *int
}

func (g markerGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	*g.reads++
	marker, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: marker != nil, Status: marker["wipe_status"]}, err
}

// replay is one case answered by the Go handler, and the reads Go billed for it.
type replay struct {
	status int
	header http.Header
	body   []byte
	reads  int
}

func cursorLever(env map[string]string) bool {
	var levers map[string]any
	return json.Unmarshal([]byte(env["FIRESTORE_READ_LEVERS"]), &levers) == nil && levers["conversation_list_cursor"] == float64(100)
}

// serve seeds a case's given.firestore and answers its request with the Go unit.
func serve(t *testing.T, bench docstoretest.Bench, c corpusCase) replay {
	t.Helper()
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
	metrics, err := conversationviews.NewReadMetrics(prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	var reads int
	store := conversationviews.New(bench.Store, crypt.New(corpusSecret)).WithList(conversationviews.ListConfig{
		Cursor: pagecursor.New([]byte(corpusSecret), time.Hour), CursorEnabled: cursorLever(c.Given.Env),
		MaxDocuments: 25_000, ReadBudget: 24 * time.Second, Home: readmodel.HomeConfig{}, Zones: rowfacts.NewZoneCache(16),
	}, clk, metrics).WithSourceForTest(func(src readmodel.Source) readmodel.Source { return tally{src, &reads} })
	kit, err := apitest.Mount(conversations.Unit(store, clk), apitest.Deps{
		Gate: markerGate{bench.Store, &reads}, Limiter: apitest.Unlimited{}, Clock: clk,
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
	if res.Code != http.StatusForbidden {
		reads++ // the deletion fence's marker read inside the snapshot; the gate refuses a 403 first
	}
	return replay{status: res.Code, header: res.Header(), body: res.Body.Bytes(), reads: reads}
}

// canonical is a JSON body with object keys sorted and numbers kept as written. A store update
// time Go wrote inside the replay window reads as the recorder's <server-timestamp> mask.
func canonical(t *testing.T, raw []byte, window [2]time.Time) string {
	t.Helper()
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var v any
	if err := d.Decode(&v); err != nil {
		return "unparsable: " + string(raw)
	}
	v = mask(v, window)
	out, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(out)
}

func mask(v any, window [2]time.Time) any {
	switch x := v.(type) {
	case map[string]any:
		for key, item := range x {
			if s, ok := item.(string); ok && key == "updated_at" {
				if at, err := time.Parse(time.RFC3339Nano, s); err == nil && !at.Before(window[0]) && !at.After(window[1]) {
					x[key] = readmodeltest.ServerTimestamp
					continue
				}
			}
			x[key] = mask(item, window)
		}
	case []any:
		for i := range x {
			x[i] = mask(x[i], window)
		}
	}
	return v
}

// mismatch compares Go's answer with Python's recorded one: the status, every header Python
// sent, no X-Omi or Retry-After header Python did not send, and the canonical body.
func mismatch(t *testing.T, c corpusCase, got replay, window [2]time.Time) string {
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
	if want, have := canonical(t, c.Then.Body, window), canonical(t, got.body, window); want != have {
		diffs = append(diffs, "body\n  want "+want+"\n  have "+have)
	}
	return strings.Join(diffs, "; ")
}

// TestCorpusCapturePoll replays every recorded capture-poll case (conversations-read-capture-*)
// against the Go handler on the Firestore emulator. Score 1.00 is every case equal; the log
// carries Go's billed reads beside Python's recorded cost.
func TestCorpusCapturePoll(t *testing.T) {
	bench := docstoretest.Open(t) // skips without FIRESTORE_EMULATOR_HOST; never a real project
	cases := loadCases(t, "conversations-read-capture-*.json")
	if len(cases) != 15 {
		t.Fatalf("%d capture cases, want 15", len(cases))
	}
	pass := 0
	table := []string{"| case | Python reads | Go reads |", "| --- | ---: | ---: |"}
	for _, c := range cases {
		start := clock.System{}.Now().Add(-time.Second)
		got := serve(t, bench, c)
		window := [2]time.Time{start, clock.System{}.Now().Add(time.Second)}
		if diff := mismatch(t, c, got, window); diff != "" {
			t.Errorf("%s: %s", c.ID, diff)
		} else {
			pass++
		}
		table = append(table, "| "+strings.TrimPrefix(c.ID, "conversations-read-")+" | "+strconv.Itoa(c.Then.Cost.FirestoreReads)+" | "+strconv.Itoa(got.reads)+" |")
		if got.reads > c.Then.Cost.FirestoreReads {
			t.Errorf("%s: Go billed %d reads, Python %d", c.ID, got.reads, c.Then.Cost.FirestoreReads)
		}
	}
	t.Logf("corpus score %d/%d\n%s", pass, len(cases), strings.Join(table, "\n"))
}

