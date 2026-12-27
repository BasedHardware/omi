package conversationviews

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"maps"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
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
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	corpusDir = "../../../parity/corpus/conversations-read"
	// corpusSecret is backend/testing/e2e/conftest.py's synthetic ENCRYPTION_SECRET, which the
	// recorder ran with: it sealed the enhanced rows and signed Python's cursors.
	corpusSecret = "test-encryption-secret-for-e2e-testing-32chars!"
)

// corpusDoc is one seeded Firestore document: its fields as Firestore values.
type corpusDoc struct {
	Fields map[string]json.RawMessage `json:"fields"`
}

// corpusCase is the part of a recorded parity-case/v1 file the replay reads.
type corpusCase struct {
	ID    string `json:"id"`
	Given struct {
		Clock     string               `json:"clock"`
		Env       map[string]string    `json:"env"`
		Firestore map[string]corpusDoc `json:"firestore"`
		// Packed is a large seed: gzip+base64 of the same path → document map.
		Packed *struct {
			Encoding string `json:"encoding"`
			Data     string `json:"data"`
		} `json:"firestore_packed"`
		Redis map[string]string `json:"redis"`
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
func meteredStore(t *testing.T, b docstoretest.Bench) (*docstore.Store, *readTally) {
	t.Helper()
	reads := new(readTally)
	return openStore(t, b, func(collection, _, _ string, n int) {
		if collection == "users/deleted_conversations" {
			reads.markers += n
		} else {
			reads.rows += n
		}
	}), reads
}

func openStore(t *testing.T, b docstoretest.Bench, read func(collection, kind, caller string, n int)) *docstore.Store {
	t.Helper()
	host := os.Getenv(docstoretest.HostEnv)
	if host == "" {
		t.Fatal("the corpus replay runs only on the Firestore emulator")
	}
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(b.Raw.Doc("users/owner").Path, "/")[1]
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    read,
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
	return store
}

// readTally is the reads Firestore billed: deletion markers, and everything else.
type readTally struct{ rows, markers int }

func hasKey(env map[string]string, key string) bool {
	_, set := env[key]
	return set
}

// corpusGate is apid's deletion gate (cmd/apid batch.Status) over the emulator.
type corpusGate struct{ docs *docstore.Store }

func (g corpusGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	marker, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: marker != nil, Status: marker["wipe_status"]}, err
}

// replay is one case answered by the Go handler, and the reads Go billed for it.
type corpusReply struct {
	status int
	header http.Header
	body   []byte
	reads  readTally
	// refused is the counted reason when the store refused (conversations.ErrRefused).
	refused string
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
	docs := c.Given.Firestore
	if p := c.Given.Packed; p != nil {
		docs = unpackSeed(t, c.ID, p.Encoding, p.Data)
	}
	for path, doc := range docs {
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
	reg := prometheus.NewRegistry()
	metrics, err := NewReadMetrics(reg)
	if err != nil {
		t.Fatal(err)
	}
	metered, reads := meteredStore(t, bench)
	rc := redistest.Open(t, os.Getenv) // skips without REDIS_TEST_ADDR unless TEST_REDIS_REQUIRED=1
	seedRedis(t, rc, c.Given.Redis)
	home := readmodel.HomeConfig{}
	for _, key := range homeproject.ConfigKeys() {
		if value, set := c.Given.Env[key]; set {
			home[key] = value
		}
	}
	store := New(metered, crypt.New(corpusSecret)).WithList(ListConfig{
		Cursor: pagecursor.New([]byte(corpusSecret), time.Hour), CursorEnabled: corpusCursorLever(c.Given.Env),
		MaxDocuments: corpusMaxDocuments(c.Given.Env), ReadBudget: corpusReadBudget(c.Given.Env), Home: home, Zones: rowfacts.NewZoneCache(16),
		LiveRecapCohort:  c.Given.Env["CONVERSATIONS_V3_LIVE_RECAP_COHORT"],
		LiveRecapSet:     hasKey(c.Given.Env, "CONVERSATIONS_V3_LIVE_RECAP_COHORT"),
		LeanSkip:         !slices.Contains([]string{"0", "false", "off", "no"}, strings.ToLower(strings.TrimSpace(c.Given.Env["OMI_LIST_LEAN_SKIP_ENABLED"]))),
		IndexedListReads: slices.Contains([]string{"1", "true", "on", "yes"}, strings.ToLower(strings.TrimSpace(c.Given.Env["OMI_INDEXED_LIST_READS_ENABLED"]))),
		Redis:            homemode.RedisExists(rc), Caches: homemode.NewCaches(),
		Env: func(key string) (string, bool) {
			value, set := c.Given.Env[key]
			return value, set
		},
	}, clk, metrics)
	if stage := c.Given.Env["OMI_ENV_STAGE"]; stage != "" {
		// read_admissions reads batch jobs only on the prod and dev stages, as Python ran.
		store = store.WithBatchStage(stage, slog.Default())
	}
	kit, err := apitest.Mount(conversations.Unit(store, clk), apitest.Deps{
		Gate: corpusGate{metered}, Limiter: apitest.Unlimited{}, Clock: clk,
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
	owner := strings.TrimPrefix(req.Header.Get("Authorization"), "Bearer "+apitest.TestAdminKey)
	before := ownerKeys(t, rc, owner)
	kit.Handler().ServeHTTP(res, req)
	if diff := keyChanges(before, ownerKeys(t, rc, owner)); diff != "" {
		t.Errorf("%s: the read wrote Redis: %s", c.ID, diff)
	}
	reply := corpusReply{status: res.Code, header: res.Header(), body: res.Body.Bytes(), reads: *reads}
	checkShape(t, c.ID, req, res.Code, series(t, reg))
	if reason, ok := acceptedRefusals[c.ID]; ok {
		var counted dto.Metric
		route := routeDetail
		if c.When.Path == "/v1/conversations" {
			route = routeList
		}
		if err := metrics.counter(route, reason).WithLabelValues(route, reason).Write(&counted); err != nil {
			t.Fatal(err)
		}
		if counted.GetCounter().GetValue() == 1 {
			reply.refused = reason
		}
	}
	return reply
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
	if diff, pinned := acceptedRefusal(c, got); pinned {
		retry := "2"
		if stays[acceptedRefusals[c.ID]] {
			retry = ""
		}
		if diff == "" && (got.header.Get("Retry-After") != retry || !strings.Contains(string(got.body), "Conversation projection unavailable")) {
			diff = "refusal answer: Retry-After " + got.header.Get("Retry-After") + ", body " + string(got.body)
		}
		return diff
	}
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

// servedDetail is a detail case of a shape the route serves (conversations.ShapeReason ""):
// the status poll and the plain read without translation or the explicit-open header.
func servedDetail(c corpusCase) bool {
	query := url.Values{}
	for _, pair := range c.When.Query {
		query.Add(pair[0], pair[1])
	}
	header := http.Header{}
	for _, pair := range c.When.Headers {
		header.Add(pair[0], pair[1])
	}
	return conversations.ShapeReason(c.When.Path, query, header.Get, conversations.ShapeLevers{}) == ""
}

// replayCorpus replays recorded cases on the Firestore emulator through the handler. Score 1.00 is every case equal. Go never bills more reads than Python's
// recorded cost; the log carries both. The corpus is older than Python's own marker check
// (database/conversations.py:_checked_list_rows), so Go's markers are bounded by markerLimit. The set comes from the corpus, never a fixed count.
func replayCorpus(t *testing.T, cases []corpusCase) {
	t.Helper()
	if len(cases) == 0 {
		t.Fatal("no corpus cases of this shape")
	}
	pass := 0
	table := []string{"| case | status | Python reads | Go reads + markers |", "| --- | ---: | ---: | ---: |"}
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
				strconv.Itoa(c.Then.Cost.FirestoreReads)+" | "+strconv.Itoa(got.reads.rows)+" + "+strconv.Itoa(got.reads.markers)+" |")
			if got.reads.rows > c.Then.Cost.FirestoreReads || got.reads.markers > markerLimit(c) {
				t.Errorf("Go billed %+v reads, Python %d", got.reads, c.Then.Cost.FirestoreReads)
			}
		})
	}
	t.Logf("corpus score %d/%d\n%s", pass, len(cases), strings.Join(table, "\n"))
}

// markerLimit is one marker for each row Python served, or each hop a detail read may follow;
// one more for the row a spent budget cuts after its markers were due.
func markerLimit(c corpusCase) int {
	var rows []json.RawMessage
	if json.Unmarshal(c.Then.Body, &rows) != nil {
		return 3
	}
	return len(rows) + 1
}

func casesWhere(t *testing.T, pattern string, keep func(corpusCase) bool) []corpusCase {
	t.Helper()
	var out []corpusCase
	for _, c := range loadCases(t, pattern) {
		if keep(c) {
			out = append(out, c)
		}
	}
	return out
}

// TestCorpusCapturePoll replays every recorded capture-poll case (conversations-read-capture-*).
func TestCorpusCapturePoll(t *testing.T) {
	replayCorpus(t, loadCases(t, "conversations-read-capture-*.json"))
}

// TestCorpusDetail replays every recorded detail case of a served shape (the status poll and
// the plain read) through the handler, exactly as Python answered it.
func TestCorpusDetail(t *testing.T) {
	replayCorpus(t, casesWhere(t, "conversations-read-detail-*.json", servedDetail))
}

// TestCorpusDetailExplicitOpen replays the explicit open (X-Omi-Recording-Detail: 1), which
// stays on Python by route rule, through the handler: the decode answers 503 without
// Retry-After before any row is read (the shell's deletion gate reads at admission, as on
// every route).
func TestCorpusDetailExplicitOpen(t *testing.T) {
	cases := casesWhere(t, "conversations-read-detail-*.json", func(c corpusCase) bool { return !servedDetail(c) })
	if len(cases) == 0 {
		t.Fatal("no explicit-open case")
	}
	for _, c := range cases {
		t.Run(strings.TrimPrefix(c.ID, "conversations-read-"), func(t *testing.T) {
			got := serveCase(t, c)
			if got.status != http.StatusServiceUnavailable || got.header.Get("Retry-After") != "" ||
				!strings.Contains(string(got.body), "Conversation projection unavailable") {
				t.Errorf("want 503 without Retry-After, got %d %q %s", got.status, got.header.Get("Retry-After"), got.body)
			}
			if got.reads.rows > c.Then.Cost.FirestoreReads || got.reads.markers != 0 {
				t.Errorf("Go billed %+v reads, Python %d", got.reads, c.Then.Cost.FirestoreReads)
			}
		})
	}
}

// TestDetailOpenEnrichmentOwed is the plain read of a deferred row Python enriches on open (a
// lease write and an LLM pass, which the recorder cannot run hermetically): the recorded
// idle-backlog row without idle_backlog. Go refuses it before the body, counted as
// enrichment_owed, with a 503 that keeps the request on Python's side of the contract.
func TestDetailOpenEnrichmentOwed(t *testing.T) {
	cases := loadCases(t, "conversations-read-detail-open-deferred-idle.json")
	c := cases[0]
	path := "users/uid-test-conv-detail-open/conversations/o-deferred-idle"
	row, ok := c.Given.Firestore[path]
	if _, idle := row.Fields["idle_backlog"]; !ok || !idle {
		t.Fatalf("%s: no idle_backlog row at %s", c.ID, path)
	}
	fields := maps.Clone(row.Fields)
	delete(fields, "idle_backlog")
	c.Given.Firestore = maps.Clone(c.Given.Firestore)
	c.Given.Firestore[path] = corpusDoc{Fields: fields}
	c.ID = enrichmentOwedCase
	got := serveCase(t, c)
	if got.status != http.StatusServiceUnavailable || got.refused != reasonEnrichmentOwed || got.header.Get("Retry-After") != "" {
		t.Errorf("want 503 enrichment_owed without Retry-After, got %d %q %q", got.status, got.refused, got.header.Get("Retry-After"))
	}
	if got.reads.rows > c.Then.Cost.FirestoreReads || got.reads.markers != 1 {
		t.Errorf("Go billed %+v reads, more than Python's plain read of the same row (%d)", got.reads, c.Then.Cost.FirestoreReads)
	}
}
