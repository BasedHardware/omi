// Package apidreplay replays recorded-Python parity cases against apid's units, wired as
// cmd/apid wires them. Only a binary may wire adapters into units, so the replay lives under
// cmd/ and is a test-only package. The cases are recorded by backend-go/parity/port_goldens.
package apidreplay

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/inboxwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	caseUID     = "uid-test-w1"
	projectMark = "<project>"
	serverTime  = "<server-timestamp>"
	ttlSlack    = 2
)

// parityCase is a parity-case/v1 file. ExpectGo, when set, replaces Then: an omission the
// design approved, never a difference found by replay.
type parityCase struct {
	Unit  string `json:"unit"`
	ID    string `json:"id"`
	Given struct {
		PriorLookups int                        `json:"prior_case_lookups"`
		Objects      map[string]any             `json:"objects"`
		Providers    []modelProvider            `json:"providers"`
		Variables    map[string]string          `json:"env"`
		Clock        time.Time                  `json:"clock"`
		Firestore    map[string]json.RawMessage `json:"firestore"`
		Source       string                     `json:"firestore_from"`
		Packed       *struct {
			Encoding string `json:"encoding"`
			Data     []byte `json:"data"`
			Count    int    `json:"count"`
		} `json:"firestore_packed"`
		Redis     map[string]string `json:"redis"`
		Wake      [][2]string       `json:"wake"`
		RedisDown bool              `json:"redis_down"`
	} `json:"given"`
	When struct {
		Method  string          `json:"method"`
		Path    string          `json:"path"`
		Headers [][2]string     `json:"headers"`
		Query   [][2]string     `json:"query"`
		JSON    json.RawMessage `json:"json"`
		Text    *string         `json:"text"`
	} `json:"when"`
	Then     *outcome `json:"then"`
	ExpectGo *outcome `json:"expect_go"`
}

type outcome struct {
	Cost           firestoreCost     `json:"cost"`
	Effects        []modelEffect     `json:"effects"`
	BodyGzip       []byte            `json:"body_gzip"`
	AfterGzip      []byte            `json:"firestore_after_gzip"`
	Status         int               `json:"status"`
	Headers        map[string]string `json:"headers"`
	Body           any               `json:"body"`
	FirestoreAfter map[string]any    `json:"firestore_after"`
	RedisChanged   map[string]any    `json:"redis_changed"`
}

// env is what a unit is built from: one emulator project and the test Redis, or an
// unreachable one when the case has given.redis_down.
type env struct {
	UID         string
	Objects     map[string]any
	Docs        *docstore.Store
	Redis       *redisx.Client
	Clock       clock.Clock
	Log         *slog.Logger
	Providers   []modelProvider
	Effects     []modelEffect
	Variables   map[string]string
	ProviderURL string
	Case        []byte
}

type build func(t *testing.T, e env) apix.Unit

// mountOption adjusts the shell a case runs on: the activity replay names the read-only
// routes that record.
type mountOption func(*apitest.Deps)

// replay replays every case in dir and logs `W1-PARITY <route> passed/total`.
func replay(t *testing.T, dir string, mount build, options ...mountOption) {
	t.Helper()
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" {
		if os.Getenv("TEST_FIRESTORE_REQUIRED") == "1" {
			t.Fatal("FIRESTORE_EMULATOR_HOST is not set and TEST_FIRESTORE_REQUIRED=1")
		}
		t.Skip("no Firestore emulator: run through scripts/with-firestore.sh")
	}
	rdb := redistest.Open(t, os.Getenv)
	files, err := filepath.Glob(filepath.Join(dir, "*-*.json"))
	if err != nil || len(files) == 0 {
		t.Fatalf("no cases in %s: %v", dir, err)
	}
	score := map[string][2]int{}
	for _, file := range files {
		raw, readErr := os.ReadFile(file)
		if readErr != nil {
			t.Fatal(readErr)
		}
		var probe parityCase
		if decodeErr := json.Unmarshal(raw, &probe); decodeErr != nil || probe.Then == nil {
			t.Fatalf("%s: not a recorded case: %v", file, decodeErr)
		}
		route := probe.When.Method + " " + probe.When.Path
		passed := t.Run(probe.ID, func(t *testing.T) {
			uid := redistest.Unique(t, caseUID+"-")
			// Import IDs and signed cursors bind the exact recorded owner.
			if probe.When.Path == "/v3/memory-imports/batch" || probe.When.Path == "/v3/memories/ledger-history" || probe.When.Path == "/v3/memories" {
				uid = caseUID
			} else if strings.HasPrefix(probe.When.Path, "/v1/knowledge-graph") && len(probe.When.Headers) > 0 && strings.HasSuffix(probe.When.Headers[0][1], "uid-kg-canonical") {
				uid = "uid-kg-canonical"
			}
			if owner := captureOwner(probe.When.Path); owner != "" {
				uid = owner
				if len(ownerKeys(t.Context(), t, rdb, uid)) != 0 {
					t.Fatal("capture fixture requires clean test Redis keys")
				}
			}
			replayAs(t, dir, host, rdb, raw, uid, mount, options)
		})
		s := score[route]
		s[1]++
		if passed {
			s[0]++
		}
		score[route] = s
	}
	routes := make([]string, 0, len(score))
	for route := range score {
		routes = append(routes, route)
	}
	sort.Strings(routes)
	for _, route := range routes {
		t.Logf("W1-PARITY %s %d/%d", route, score[route][0], score[route][1])
	}
}

func replayOne(t *testing.T, dir, host string, rdb *redisx.Client, raw []byte, mount build, options []mountOption) {
	t.Helper()
	replayAs(t, dir, host, rdb, raw, redistest.Unique(t, caseUID+"-"), mount, options)
}

// replayAs replays one case with uid as the recorded owner.
func replayAs(t *testing.T, dir, host string, rdb *redisx.Client, raw []byte, uid string, mount build, options []mountOption) {
	t.Helper()
	ctx := t.Context()
	// Deferral IDs, block IDs and cohort membership depend on the authenticated owner.
	if strings.Contains(t.Name(), "/chat-first-") || strings.Contains(t.Name(), "/chat-blocks-") || strings.Contains(t.Name(), "/chat-channels-") {
		uid = caseUID
	}
	var c parityCase
	raw = renameOwner(raw, uid)
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	if strings.HasPrefix(c.ID, "convwrite-feed-") {
		// Python's owner-bound cards and cursors are replayed in isolated projects.
		uid = "uid-test-feedcases"
	}
	if strings.HasPrefix(c.ID, "convwrite-final-") {
		uid = "uid-test-finalize"
	}
	if strings.Contains(c.ID, "-reminder-") && strings.HasPrefix(c.ID, "convwrite-") {
		uid = "uid-test-reminder"
	}
	if name := c.Given.Source; name != "" {
		if !strings.HasPrefix(name, "convwrite-") || filepath.Base(name) != name || c.Given.Firestore != nil || c.Given.Packed != nil {
			t.Fatal("ambiguous Firestore seed")
		}
		seed, err := os.ReadFile(filepath.Join(dir, name+".json"))
		if err != nil {
			t.Fatal(err)
		}
		var donor parityCase
		if err = json.Unmarshal(renameOwner(seed, uid), &donor); err != nil || donor.Given.Source != "" || donor.ID != name {
			t.Fatal("invalid Firestore seed", name, err)
		}
		c.Given.Firestore, c.Given.Packed = donor.Given.Firestore, donor.Given.Packed
	}
	c.unpack(t, uid)
	want := c.Then
	if c.ExpectGo != nil {
		want = c.ExpectGo
	}
	if want != nil {
		known := *want
		known.Body = withoutRecapOmissions(t, c.When.Path, want.Body)
		want = &known
	}
	project := "demo-w1-" + strings.ToLower(rand.Text()[:10])
	var cost firestoreCost
	accounting := append(append(chatAccounting(t, raw), cost.developerProbe(t, c.ID)...), memoryCosts(t, c.ID, raw)...)
	strict := strings.HasPrefix(c.ID, "synchttp-") || strings.HasPrefix(c.ID, "device-diagnostics-") || strings.HasPrefix(c.ID, "chunk-diagnostics-")
	var reads atomic.Int64
	if strict {
		t.Setenv("FIRESTORE_EMULATOR_HOST", "")
		accounting = append(accounting, docstore.Accounting{
			Enabled: func(context.Context) bool { return true },
			Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
			Write:   func(string, string, string) {},
		})
	}
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, accounting...)
	if strict {
		t.Setenv("FIRESTORE_EMULATOR_HOST", host)
	}
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	// Python's Redis is down for the request: every component the request reaches gets a
	// client for a closed port. Seeding and reading the test Redis still use rdb.
	served := rdb
	if c.Given.RedisDown {
		if served, err = redisx.New(redisx.Config{Addr: "127.0.0.1:1"}); err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() {
			if closeErr := served.Close(); closeErr != nil {
				t.Log(closeErr)
			}
		})
	}
	// As cmd/apid's openDocs: a fenced commit that rotates a batch privacy token
	// invalidates Python's batch privacy decision cache in Redis.
	docs.OnPrivacyCommits(privacywindow.New(served, clock.System{}, project, "").Invalidate)
	emulator := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	if c.ID == "entity-pages-encoded" {
		rekeyPage(t, uid, c.Given.Firestore)
	}
	seeded := emulator.seed(t, c.Given.Firestore)
	bindMutationRevision(t, &c, seeded)
	t.Cleanup(func() { deleteOwnerKeys(t, rdb, uid) })
	var extra []string
	if c.Unit == "agent-inbox" {
		extra = inboxKeys(t, rdb, uid, c.Given.Wake)
		checkInboxFence(t, c)
	}
	for key, value := range c.Given.Redis {
		if _, setErr := rdb.Do(ctx, "SET", key, value); setErr != nil {
			t.Fatal(setErr)
		}
	}
	fixed := clock.Fixed{T: c.Given.Clock}
	e := env{Case: raw, UID: uid, Objects: c.Given.Objects, Docs: docs, Redis: served, Clock: fixed, Log: slog.New(slog.DiscardHandler), Providers: c.Given.Providers, Effects: want.Effects, Variables: c.Given.Variables}
	if strings.HasPrefix(c.ID, "convwrite-") {
		e.ProviderURL = conversationStub(t, &c, uid)
	}
	deps := apitest.Deps{Gate: markerGate{docs}, Limiter: redisLimiter{served}, ActivityHook: activityHook(e), Clock: fixed}
	if c.Unit == "agent-inbox" {
		deps.Fences = []apix.Fence{inboxwire.Fence{}}
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthMCPKey] = inboxwire.Auth{Docs: docs, Redis: served, Clock: fixed}
	}
	for _, option := range options {
		option(&deps)
	}
	kit, err := apitest.Mount(mount(t, e), deps)
	if err != nil {
		t.Fatal(err)
	}
	for range c.Given.PriorLookups {
		res := httptest.NewRecorder()
		kit.Handler().ServeHTTP(res, httptest.NewRequestWithContext(ctx, "GET", "/v1/fair-use/case/missing/status", nil))
		if res.Code != 404 {
			t.Fatalf("prior case lookup: %d", res.Code)
		}
	}
	before, redisBefore := emulator.dump(t), ownerKeys(ctx, t, rdb, uid, extra...)

	if c.Unit == "agent-inbox" {
		inboxMarker(t, rdb, redisBefore, want)
	}
	started := clock.System{}.Now()
	got := httptest.NewRecorder()
	req := request(t, c)
	if c.Unit == "agent-inbox" {
		req = req.WithContext(inboxwire.Scope(req.Context()))
	}
	kit.Handler().ServeHTTP(got, req)
	if strict {
		t.Logf("Firestore reads %s Go=%d Python=%d", c.ID, reads.Load(), c.Then.Cost.Reads)
	}
	redisAfter := ownerKeys(ctx, t, rdb, uid, extra...)
	if c.When.Path == "/v1/x/oauth-url" && len(want.RedisChanged) > 0 {
		compareXState(t, rdb, got, want, redisAfter)
	}
	finished := clock.System{}.Now()
	after := emulator.dump(t)
	if c.Unit == "entity-pages" {
		revealOffers(t, uid, before, after)
	}
	in := window{started.Add(-2 * time.Second), finished.Add(2 * time.Second)}

	checkMemoryWire(t, c.ID, raw, got, want, in)
	if strings.HasPrefix(c.ID, "developer-") {
		cost.compare(t, want.Cost)
	}
	if got.Code != want.Status {
		t.Errorf("status %d, Python %d", got.Code, want.Status)
	}
	for name, value := range want.Headers {
		if g := got.Header().Get(name); g != value {
			t.Errorf("header %s: %q, Python %q", name, g, value)
		}
	}
	if strings.HasPrefix(c.ID, "developer-") && strings.Contains(got.Header().Get("Content-Type"), "json") {
		if want.Status == 204 {
			if got.Body.Len() != 0 {
				t.Error("unexpected body on no-content response")
			}
		} else {
			compareDeveloperJSON(t, in, c.When.Path, raw, got.Body.Bytes())
		}
	}
	var body, expected any
	if strict && got.Body.Len() != 0 && strings.Contains(got.Header().Get("Content-Type"), "json") {
		body, expected = exactJSON(t, got.Body.Bytes()), captureBody(t, renameOwner(raw, uid))
	} else {
		body, expected = normal(t, in.mask(speechBody(got, want.Body))), normal(t, want.Body)
	}
	if !same(t, body, expected) {
		t.Errorf("body\n  go:     %s\n  python: %s", compact(t, body), compact(t, expected))
	}
	changes := changed(t, before, after)
	if c.When.Path == "/v1/home/feed/prepare" {
		revealHome(t, uid, asObject(changes))
	}
	gotDocs, wantDocs := in.mask(changes), normal(t, want.FirestoreAfter)
	if c.When.Method == http.MethodDelete && strings.Contains(c.When.Path, "/screenshots") {
		frameCaptions(t, gotDocs, uid)
		frameCaptions(t, wantDocs, caseUID)
	}
	if c.When.Path == "/v2/sync-local-files/held-audio/commit" {
		replayDocuments(t, gotDocs)
		replayDocuments(t, wantDocs)
	}
	diffKeyed(t, "document", opaqueTokens(gotDocs), opaqueTokens(wantDocs), nil)
	redis := redisChanges(t, redisBefore, redisAfter)
	if c.When.Path == "/v2/desktop/beta/breakglass" {
		betaCacheJSON(t, redis)
	}
	captureRedis(t, c.When.Path, uid, got, redis, want.RedisChanged)
	written := strings.ReplaceAll(compact(t, redis), project, projectMark)
	redisGot := in.mask(normal(t, json.RawMessage(written)))
	redisWant := normal(t, want.RedisChanged)
	if strings.HasPrefix(c.ID, "developer-goals-") {
		maskGoalVersion(t, redisGot, uid)
		maskGoalVersion(t, redisWant, uid)
	}
	if strings.HasPrefix(c.ID, "convwrite-") {
		redisGot, redisWant = generationTokens(redisGot), generationTokens(redisWant)
	}
	diffKeyed(t, "redis key", redisGot, redisWant, sameRedisEntry)
	if t.Failed() {
		t.Logf("shell log:\n%s", kit.Logs())
	}
}

// markerGate is apid's deletion gate (cmd/apid batch.Status).
type markerGate struct{ docs *docstore.Store }

func (g markerGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, tenant)
	status, isText := fields["wipe_status"].(string)
	if !isText {
		status = ""
	}
	return apix.Marker{Exists: fields != nil, Status: status}, err
}
