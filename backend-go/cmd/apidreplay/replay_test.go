// Package apidreplay replays recorded-Python parity cases against apid's units, wired as
// cmd/apid wires them. Only a binary may wire adapters into units, so the replay lives under
// cmd/ and is a test-only package. The cases are recorded by backend-go/parity/port_goldens.
package apidreplay

import (
	"bytes"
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
	ID    string `json:"id"`
	Given struct {
		Variables   map[string]string          `json:"env"`
		HistoryRule string                     `json:"history_rule"`
		Clock       time.Time                  `json:"clock"`
		Firestore   map[string]json.RawMessage `json:"firestore"`
		Redis       map[string]string          `json:"redis"`
		RedisSets   map[string][]string        `json:"redis_sets"`
		RedisDown   bool                       `json:"redis_down"`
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

func (c parityCase) expected() *outcome {
	if c.ExpectGo != nil {
		return c.ExpectGo
	}
	return c.Then
}

type outcome struct {
	Cost struct {
		Reads  int `json:"firestore_reads"`
		Writes int `json:"firestore_writes"`
	} `json:"cost"`
	Status         int               `json:"status"`
	Headers        map[string]string `json:"headers"`
	Body           any               `json:"body"`
	FirestoreAfter map[string]any    `json:"firestore_after"`
	RedisChanged   map[string]any    `json:"redis_changed"`
}

// env is what a unit is built from: one emulator project and the test Redis, or an
// unreachable one when the case has given.redis_down.
type env struct {
	Project     string
	HistoryRule string
	Variables   map[string]string
	Docs        *docstore.Store
	Redis       *redisx.Client
	Clock       clock.Clock
	Log         *slog.Logger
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
		passed := t.Run(probe.ID, func(t *testing.T) { replayOne(t, host, rdb, raw, probe.When.Path, mount, options) })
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

func replayOne(t *testing.T, host string, rdb *redisx.Client, raw []byte, route string, mount build, options []mountOption) {
	t.Helper()
	ctx := t.Context()
	uid := redistest.Unique(t, caseUID+"-")
	// Signed continuations, sealed transcripts and the synthetic Firebase identity bind the recorded owner.
	firebaseRead := strings.HasPrefix(route, "/v1/conversations/") && (strings.HasSuffix(route, "/analytics") || strings.HasSuffix(route, "/share-recipients"))
	if firebaseRead || route == "/v1/folders/fixture/conversations" || route == "/v3/memories" || route == "/v3/memories/ledger-history" {
		uid = caseUID
	}
	raw = renameOwner(raw, uid)
	if strings.HasPrefix(route, "/v1/conversations/") && strings.HasSuffix(route, "/title") {
		job := func(id string) string { return hashHex("search-index\x00" + id + "\x00note-" + id)[:40] }
		raw = bytes.ReplaceAll(raw, []byte(job(caseUID)), []byte(job(uid)))
	}
	var c parityCase
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	want := c.expected()
	project := "demo-w1-" + strings.ToLower(rand.Text()[:10])
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, memoryCosts(t, c)...)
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
	emulator.seed(t, c.Given.Firestore)
	t.Cleanup(func() { deleteOwnerKeys(t, rdb, uid) })
	for key, value := range c.Given.Redis {
		if _, setErr := rdb.Do(ctx, "SET", strings.ReplaceAll(key, projectMark, project), value); setErr != nil {
			t.Fatal(setErr)
		}
	}
	fixed := clock.Fixed{T: c.Given.Clock}
	e := env{Project: project, HistoryRule: c.Given.HistoryRule, Variables: c.Given.Variables, Docs: docs, Redis: served, Clock: fixed, Log: slog.New(slog.DiscardHandler)}
	if strings.HasPrefix(c.ID, "convwrite-") {
		writers := `fsr:s4:v2:["usage_month_cache","` + uid + `"]:writers`
		for _, token := range c.Given.RedisSets[writers] {
			if _, setErr := rdb.Do(ctx, "SADD", writers, token); setErr != nil {
				t.Fatal(setErr)
			}
		}
		for _, key := range []string{"TYPESENSE_HOST", "FIREBASE_AUTH_EMULATOR_HOST"} {
			if e.Variables[key] == "127.0.0.1" {
				e.Variables[key] = providerOrigin(t, uid, raw)
			}
		}
	}
	deps := apitest.Deps{Gate: markerGate{docs}, Limiter: redisLimiter{served}, ActivityHook: activityHook(e), Clock: fixed}
	if firebaseRead {
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	}
	for _, option := range options {
		option(&deps)
	}
	kit, err := apitest.Mount(mount(t, e), deps)
	if err != nil {
		t.Fatal(err)
	}
	before, redisBefore := emulator.dump(t), ownerKeys(ctx, t, rdb, uid)
	if strings.HasPrefix(c.ID, "convwrite-") {
		t.Cleanup(func() {
			if _, e := rdb.Do(context.WithoutCancel(ctx), "SREM", "public-memories", "note-"+uid); e != nil {
				t.Error(e)
			}
		})
		for _, id := range c.Given.RedisSets["public-memories"] {
			if id != "note-"+uid {
				t.Fatal("expected a replay-scoped conversation")
			}
			if _, e := rdb.Do(ctx, "SADD", "public-memories", id); e != nil {
				t.Fatal(e)
			}
		}
		publicHint(t, ctx, rdb, uid, redisBefore)
	}
	started := clock.System{}.Now()
	got := httptest.NewRecorder()
	kit.Handler().ServeHTTP(got, request(t, c))
	redisAfter := ownerKeys(ctx, t, rdb, uid)
	finished := clock.System{}.Now()
	after := emulator.dump(t)
	in := window{started.Add(-2 * time.Second), finished.Add(2 * time.Second)}

	checkMemoryWire(t, c.ID, raw, got, want, in)
	checkProductContent(t, c.ID, got.Body.String())
	if got.Code != want.Status {
		t.Errorf("status %d, Python %d", got.Code, want.Status)
	}
	for name, value := range want.Headers {
		if g := got.Header().Get(name); g != value {
			t.Errorf("header %s: %q, Python %q", name, g, value)
		}
	}
	if body := normal(t, in.mask(responseBody(got))); !same(t, body, normal(t, want.Body)) {
		t.Errorf("body\n  go:     %s\n  python: %s", compact(t, body), compact(t, want.Body))
	}
	diffKeyed(t, "document", opaqueTokens(actionTokens(t, c.ID, in.mask(changed(t, before, after)))), opaqueTokens(actionTokens(t, c.ID, normal(t, want.FirestoreAfter))), nil)
	if strings.HasPrefix(c.ID, "convwrite-") {
		checkSignals(t, ctx, rdb, uid, redisAfter, want.RedisChanged)
	}
	written := strings.ReplaceAll(compact(t, redisChanges(t, redisBefore, redisAfter)), project, projectMark)
	diffKeyed(t, "redis key", in.mask(normal(t, json.RawMessage(written))), normal(t, want.RedisChanged), sameRedisEntry)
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
	"batch_pipeline_privacy/":          {"memo_token"},
	"/episode_links/home_feed_control": {"generation", "policy_epoch"},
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
