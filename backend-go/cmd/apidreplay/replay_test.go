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
	"maps"
	"math"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"slices"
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
		IDSeed                int                        `json:"id_seed"`
		Objects               map[string]any             `json:"objects"`
		Variables             map[string]string          `json:"env"`
		Clock                 time.Time                  `json:"clock"`
		Firestore             map[string]json.RawMessage `json:"firestore"`
		Redis                 map[string]string          `json:"redis"`
		RedisDown             bool                       `json:"redis_down"`
		DeletionAtExpiryCheck map[string]json.RawMessage `json:"deletion_at_expiry_check"`
		Disconnect            string                     `json:"disconnect"`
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
	Status             int               `json:"status"`
	Headers            map[string]string `json:"headers"`
	Body               any               `json:"body"`
	SpeechObjectsAfter []string          `json:"speech_objects_after"`
	FirestoreAfter     map[string]any    `json:"firestore_after"`
	RedisChanged       map[string]any    `json:"redis_changed"`
}

// env is what a unit is built from: one emulator project and the test Redis, or an
// unreachable one when the case has given.redis_down.
type env struct {
	IDSeed       int
	Objects      map[string]any
	Variables    map[string]string
	Docs         *docstore.Store
	Redis        *redisx.Client
	Clock        clock.Clock
	Log          *slog.Logger
	ProviderCall func(int)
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
		passed := t.Run(probe.ID, func(t *testing.T) { replayOne(t, host, rdb, raw, probe.When.Path, probe.ID, mount, options) })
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

func replayOne(t *testing.T, host string, rdb *redisx.Client, raw []byte, route, id string, mount build, options []mountOption) {
	t.Helper()
	ctx := t.Context()
	uid := redistest.Unique(t, caseUID+"-")
	// Signed continuations and sealed transcripts are bound to the recorded owner.
	if route == "/v1/folders/fixture/conversations" || route == "/v3/memories" || route == "/v3/memories/ledger-history" ||
		id == "owner-people-people-encrypted-assignment" || strings.HasPrefix(id, "speakers-settings-") ||
		strings.HasPrefix(id, "speakers-matches-") || strings.HasPrefix(id, "speakers-picker-") || strings.Contains(id, "-job-sealed-") {
		uid = caseUID
	}
	raw = renameOwner(raw, uid)
	var c parityCase
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	want := c.Then
	if c.ExpectGo != nil {
		want = c.ExpectGo
	}
	project := "demo-w1-" + strings.ToLower(rand.Text()[:10])
	costs := memoryCosts(t, c.ID, raw)
	onCall, serve := taskDisconnect(t, c.Given.Disconnect, costs)
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, costs...)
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
		if _, setErr := rdb.Do(ctx, "SET", key, value); setErr != nil {
			t.Fatal(setErr)
		}
	}
	fixed := clock.Fixed{T: c.Given.Clock}
	e := env{IDSeed: c.Given.IDSeed, Objects: c.Given.Objects, Variables: c.Given.Variables, Docs: docs, Redis: served, Clock: fixed, Log: slog.New(slog.DiscardHandler), ProviderCall: onCall}
	deps := apitest.Deps{Gate: markerGate{docs}, Limiter: redisLimiter{served}, ActivityHook: activityHook(e), Clock: fixed}
	if marker := c.Given.DeletionAtExpiryCheck; len(marker) != 0 {
		e.Clock, e.ProviderCall = taskDeletionAtExpiry(t, fixed, func() { emulator.seed(t, marker) })
	}
	for _, option := range options {
		option(&deps)
	}
	kit, err := apitest.Mount(mount(t, e), deps)
	if err != nil {
		t.Fatal(err)
	}
	before, redisBefore := emulator.dump(t), ownerKeys(ctx, t, rdb, uid)

	started := clock.System{}.Now()
	got := httptest.NewRecorder()
	serve(kit.Handler(), got, request(t, c))
	redisAfter := ownerKeys(ctx, t, rdb, uid)
	if taskIntegrationCase(c.ID) {
		oauthURLState(t, got, rdb, uid, c.ID, redisAfter)
	}
	finished := clock.System{}.Now()
	after := emulator.dump(t)
	taskConnectionID(t, c.ID, uid, after, want)
	in := window{started.Add(-2 * time.Second), finished.Add(2 * time.Second)}

	if want.SpeechObjectsAfter != nil {
		names := []string{}
		for key := range e.Objects {
			names = append(names, strings.TrimPrefix(key, "speaker-fixture/"))
		}
		sort.Strings(names)
		if !same(t, names, want.SpeechObjectsAfter) {
			t.Errorf("speech objects %v, Python %v", names, want.SpeechObjectsAfter)
		}
	}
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
	actual, wanted := opaqueTokens(in.mask(changed(t, before, after))), opaqueTokens(normal(t, want.FirestoreAfter))
	if strings.HasPrefix(c.ID, "speakers-delete-") || strings.HasPrefix(c.ID, "speakers-restore-") ||
		strings.HasPrefix(c.ID, "speakers-settings-") || strings.HasPrefix(c.ID, "speakers-shown-") || strings.HasPrefix(c.ID, "speakers-extra-") {
		speakerDocuments(t, uid, actual)
		speakerDocuments(t, caseUID, wanted)
	}
	// Firestore tags distinguish numeric types on the wire. After opening
	// compressed fields, keep the decoder's int64 and float64 distinct too.
	diffKeyed(t, "document", actual, wanted, func(_ *testing.T, a, b any) bool {
		return sameStored(a, b)
	})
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
	target := strings.ReplaceAll(c.When.Path, " ", "%20")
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

// sameStored compares decoded JSON directly. Marshaling would turn a
// whole float64 into the same token as an int64.
func sameStored(a, b any) bool {
	switch v := a.(type) {
	case map[string]any:
		w, ok := b.(map[string]any)
		return ok && maps.EqualFunc(v, w, sameStored)
	case []any:
		w, ok := b.([]any)
		return ok && slices.EqualFunc(v, w, sameStored)
	default:
		return a == b
	}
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
