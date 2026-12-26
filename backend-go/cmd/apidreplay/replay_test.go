// Package apidreplay replays recorded-Python parity cases against apid's units, wired as
// cmd/apid wires them. Only a binary may wire adapters into units, so the replay lives under
// cmd/ and is a test-only package. The cases are recorded by backend-go/parity/port_goldens.
package apidreplay

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/rand"
	"encoding/json"
	"io"
	"log/slog"
	"math"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strings"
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
	Status         int               `json:"status"`
	Headers        map[string]string `json:"headers"`
	Body           any               `json:"body"`
	FirestoreAfter map[string]any    `json:"firestore_after"`
	RedisChanged   map[string]any    `json:"redis_changed"`
}

// env is what a unit is built from: one emulator project and the test Redis, or an
// unreachable one when the case has given.redis_down.
type env struct {
	UID       string
	Objects   map[string]any
	Docs      *docstore.Store
	Redis     *redisx.Client
	Clock     clock.Clock
	Log       *slog.Logger
	Providers []modelProvider
	Effects   []modelEffect
	Variables map[string]string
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
		passed := t.Run(probe.ID, func(t *testing.T) { replayOne(t, host, rdb, raw, mount, options) })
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

func (c *parityCase) unpack(t *testing.T, uid string) {
	t.Helper()
	if packed := c.Given.Packed; packed != nil {
		if packed.Encoding != "gzip+base64" || len(c.Given.Firestore) != 0 {
			t.Fatal("invalid packed seed")
		}
		zr, err := gzip.NewReader(bytes.NewReader(packed.Data))
		if err != nil {
			t.Fatal(err)
		}
		data, readErr := io.ReadAll(zr)
		if err = zr.Close(); err != nil || readErr != nil {
			t.Fatal("unpack seed", err, readErr)
		}
		if err = json.Unmarshal(renameOwner(data, uid), &c.Given.Firestore); err != nil || len(c.Given.Firestore) != packed.Count {
			t.Fatal("packed documents", err)
		}
	}
}

func replayOne(t *testing.T, host string, rdb *redisx.Client, raw []byte, mount build, options []mountOption) {
	t.Helper()
	ctx := t.Context()
	uid := redistest.Unique(t, caseUID+"-")
	// Deferral IDs, block IDs and cohort membership depend on the authenticated owner.
	if strings.Contains(t.Name(), "/chat-first-") || strings.Contains(t.Name(), "/chat-blocks-") || strings.Contains(t.Name(), "/chat-channels-") {
		uid = caseUID
	}
	var c parityCase
	if err := json.Unmarshal(renameOwner(raw, uid), &c); err != nil {
		t.Fatal(err)
	}
	c.unpack(t, uid)
	want := c.Then
	if c.ExpectGo != nil {
		want = c.ExpectGo
	}
	project := "demo-w1-" + strings.ToLower(rand.Text()[:10])
	var cost firestoreCost
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, append(chatAccounting(t, raw), cost.developerProbe(t, c.ID)...)...)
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
	emulator.seed(t, c.Given.Firestore)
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
	e := env{UID: uid, Objects: c.Given.Objects, Docs: docs, Redis: served, Clock: fixed, Log: slog.New(slog.DiscardHandler), Providers: c.Given.Providers, Effects: want.Effects, Variables: c.Given.Variables}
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
	redisAfter := ownerKeys(ctx, t, rdb, uid, extra...)
	finished := clock.System{}.Now()
	after := emulator.dump(t)
	if c.Unit == "entity-pages" {
		revealOffers(t, uid, before, after)
	}
	in := window{started.Add(-2 * time.Second), finished.Add(2 * time.Second)}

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
			compareDeveloperJSON(t, in, renameOwner(raw, uid), got.Body.Bytes())
		}
	}
	if body := normal(t, in.mask(responseBody(got))); !same(t, body, normal(t, want.Body)) {
		t.Errorf("body\n  go:     %s\n  python: %s", compact(t, body), compact(t, want.Body))
	}
	diffKeyed(t, "document", opaqueTokens(in.mask(changed(t, before, after))), opaqueTokens(normal(t, want.FirestoreAfter)), nil)
	written := strings.ReplaceAll(compact(t, redisChanges(t, redisBefore, redisAfter)), project, projectMark)
	redisGot := in.mask(normal(t, json.RawMessage(written)))
	redisWant := normal(t, want.RedisChanged)
	if strings.HasPrefix(c.ID, "developer-goals-") {
		maskGoalVersion(t, redisGot, uid)
		maskGoalVersion(t, redisWant, uid)
	}
	diffKeyed(t, "redis key", redisGot, redisWant, sameRedisEntry)
	if t.Failed() {
		t.Logf("shell log:\n%s", kit.Logs())
	}
}

func request(t *testing.T, c parityCase) *http.Request {
	t.Helper()
	var body io.Reader
	switch {
	case c.When.Text != nil:
		body = strings.NewReader(*c.When.Text)
	case c.When.JSON != nil:
		body = bytes.NewReader(c.When.JSON)
	}
	q := url.Values{}
	for _, pair := range c.When.Query {
		q.Add(pair[0], pair[1])
	}
	target := c.When.Path
	if len(q) > 0 {
		target += "?" + q.Encode()
	}
	req := httptest.NewRequestWithContext(t.Context(), c.When.Method, target, body)
	if c.When.JSON != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	for _, h := range c.When.Headers {
		req.Header.Set(h[0], h[1])
	}
	return req
}

func responseBody(got *httptest.ResponseRecorder) any {
	if got.Body.Len() == 0 {
		return nil
	}
	if strings.Contains(got.Header().Get("Content-Type"), "json") {
		var v any
		if json.Unmarshal(got.Body.Bytes(), &v) == nil {
			return v
		}
	}
	return map[string]any{"$text": got.Body.String()}
}

// diffKeyed reports every key whose value differs, and keys only one side wrote.
func diffKeyed(t *testing.T, what string, got, want any, equal func(t *testing.T, a, b any) bool) {
	t.Helper()
	g := asObject(got)
	w := asObject(want)
	keys := map[string]bool{}
	for k := range g {
		keys[k] = true
	}
	for k := range w {
		keys[k] = true
	}
	names := make([]string, 0, len(keys))
	for k := range keys {
		names = append(names, k)
	}
	sort.Strings(names)
	if equal == nil {
		equal = same
	}
	for _, k := range names {
		gv, inGo := g[k]
		wv, inPy := w[k]
		switch {
		case !inGo:
			t.Errorf("%s %s: Python wrote %s, Go did not", what, k, compact(t, wv))
		case !inPy:
			t.Errorf("%s %s: Go wrote %s, Python did not", what, k, compact(t, gv))
		case !equal(t, gv, wv):
			t.Errorf("%s %s\n  go:     %s\n  python: %s", what, k, compact(t, gv), compact(t, wv))
		}
	}
}

func asObject(v any) map[string]any {
	if m, ok := v.(map[string]any); ok {
		return m
	}
	return map[string]any{}
}

// sameRedisEntry allows the TTL to have run down by a second or two; type and value must match.
func sameRedisEntry(t *testing.T, a, b any) bool {
	t.Helper()
	ga, gok := a.(map[string]any)
	wa, wok := b.(map[string]any)
	if !gok || !wok {
		return same(t, a, b)
	}
	gt, gNum := ga["ttl"].(float64)
	wt, wNum := wa["ttl"].(float64)
	if !gNum || !wNum || math.Abs(gt-wt) > ttlSlack || (gt < 0) != (wt < 0) {
		return false
	}
	return same(t, ga["type"], wa["type"]) && same(t, ga["value"], wa["value"])
}

// opaqueFields are fields holding a fresh random token on each runtime, by collection: a case
// requires that the token was written, not its bytes.
var opaqueFields = map[string][]string{
	"/conversations/chat-first-e2e-capture-v1": {"home_source_version"},
	"batch_pipeline_privacy/":                  {"memo_token"},
	"/episode_links/home_feed_control":         {"generation", "policy_epoch"},
}

// opaqueTokens replaces each such token with one placeholder.
func opaqueTokens(v any) any {
	for path, doc := range asObject(v) {
		fields := asObject(asObject(doc)["fields"])
		for marker, names := range opaqueFields {
			if !strings.Contains(path, marker) {
				continue
			}
			for _, name := range names {
				if _, ok := fields[name]; ok {
					fields[name] = map[string]any{"stringValue": "<token>"}
				}
			}
		}
	}
	return v
}

// same compares two JSON-shaped values by their canonical encoding (sorted keys).
func same(t *testing.T, a, b any) bool {
	t.Helper()
	return compact(t, a) == compact(t, b)
}

func compact(t *testing.T, v any) string {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("encode %v: %v", v, err)
	}
	return string(b)
}

// normal is v after a JSON round trip, so recorded and observed values compare as the same
// types; nothing becomes an empty object.
func normal(t *testing.T, v any) any {
	t.Helper()
	raw, ok := v.(json.RawMessage)
	if !ok {
		raw = json.RawMessage(compact(t, v))
	}
	var out any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatalf("decode %s: %v", raw, err)
	}
	if out == nil {
		return map[string]any{}
	}
	return out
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
