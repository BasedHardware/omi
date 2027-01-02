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

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	caseUID     = "uid-test-w1"
	projectMark = "<project>"
	serverTime  = "<server-timestamp>"
	ttlSlack    = 2
)

// parityCase always uses the recorded Python outcome.
type parityCase struct {
	ID     string `json:"id"`
	Python struct {
		Commit string `json:"commit"`
	} `json:"python"`
	Given struct {
		RefuseRead            string                     `json:"refuse_read"`
		HistoryPayload        string                     `json:"history_payload"`
		FirebaseName          string                     `json:"firebase_name"`
		Variables             map[string]string          `json:"env"`
		HistoryRule           string                     `json:"history_rule"`
		Clock                 time.Time                  `json:"clock"`
		Firestore             map[string]json.RawMessage `json:"firestore"`
		Redis                 map[string]string          `json:"redis"`
		RedisSets             map[string][]string        `json:"redis_sets"`
		RedisDown             bool                       `json:"redis_down"`
		RedisZSets            json.RawMessage            `json:"redis_zsets"`
		IDSeed                int                        `json:"id_seed"`
		Objects               map[string]any             `json:"objects"`
		DeletionAtExpiryCheck map[string]json.RawMessage `json:"deletion_at_expiry_check"`
		Disconnect            string                     `json:"disconnect"`
		RedisTTL              map[string]int             `json:"redis_ttl"`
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
	ExpectGo any      `json:"expect_go"`
}

type outcome struct {
	Cost struct {
		Reads   int `json:"firestore_reads"`
		Writes  int `json:"firestore_writes"`
		Deletes int `json:"firestore_deletes"`
	} `json:"cost"`
	Status             int               `json:"status"`
	Headers            map[string]string `json:"headers"`
	Body               any               `json:"body"`
	SpeechObjectsAfter []string          `json:"speech_objects_after"`
	FirestoreAfter     map[string]any    `json:"firestore_after"`
	Effects            []any             `json:"effects"`
	RedisChanged       map[string]any    `json:"redis_changed"`
}

// env is what a unit is built from: one emulator project and the test Redis, or an
// unreachable one when the case has given.redis_down.
type env struct {
	Effects        []any
	Project        string
	Emulator       restEmulator
	Raw            []byte
	historyPayload string
	firebaseName   string
	HistoryRule    string
	Variables      map[string]string
	Docs           *docstore.Store
	Redis          *redisx.Client
	Clock          clock.Clock
	Log            *slog.Logger
	IDSeed         int
	Objects        map[string]any
	ProviderCall   func(int)
}

type build func(t *testing.T, e env) apix.Unit

// mountOption adjusts the shell a case runs on: the activity replay names the read-only
// routes that record.
type mountOption func(*apitest.Deps)

// replay replays every case in dir and logs `W1-PARITY <route> passed/total`.
// The cases run in parallel, each on its own Firestore project and Redis database.
func replay(t *testing.T, dir string, mount build, options ...mountOption) {
	t.Helper()
	replayCases(t, dir, (*testing.T).Parallel, mount, options)
}

// replaySerial is replay for a mount whose cases share state or change the whole process.
func replaySerial(t *testing.T, dir string, mount build, options ...mountOption) {
	t.Helper()
	replayCases(t, dir, func(*testing.T) {}, mount, options)
}

func replayCases(t *testing.T, dir string, begin func(*testing.T), mount build, options []mountOption) {
	t.Helper()
	host := docstoretest.Host()
	if host == "" {
		if os.Getenv("TEST_FIRESTORE_REQUIRED") == "1" {
			t.Fatal("FIRESTORE_EMULATOR_HOST is not set and TEST_FIRESTORE_REQUIRED=1")
		}
		t.Skip("no Firestore emulator: run through scripts/with-firestore.sh")
	}
	files, err := filepath.Glob(filepath.Join(dir, "*-*.json"))
	if err != nil || len(files) == 0 {
		t.Fatalf("no cases in %s: %v", dir, err)
	}
	score := &replayScore{routes: map[string][2]int{}}
	t.Cleanup(func() { score.log(t) }) // The cases have finished by then.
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
		t.Run(probe.ID, func(t *testing.T) {
			begin(t)
			t.Cleanup(func() { score.add(route, !t.Failed()) })
			replayOne(t, host, leaseRedis(t), raw, probe.When.Path, probe.ID, mount, options)
		})
	}
}

func replayOne(t *testing.T, host string, rdb *redisx.Client, raw []byte, route, id string, mount build, options []mountOption) {
	t.Helper()
	ctx := t.Context()
	uid, raw, firebaseRead := replayOwner(t, route, id, raw)
	var c parityCase
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	if c.ExpectGo != nil || c.Then == nil {
		t.Fatal("replay requires a Python outcome without expect_go")
	}
	want := c.Then
	project := "demo-w1-" + strings.ToLower(rand.Text()[:10])
	endpoint := host
	if c.Given.RefuseRead != "" {
		endpoint = docstoretest.RefusingEndpoint(t, host, codes.PermissionDenied, c.Given.RefuseRead)
	}
	costs := memoryCosts(t, c, raw)
	onCall, serve := taskDisconnect(t, c.Given.Disconnect, costs)
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: endpoint}, costs...)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	served := replayRedis(t, rdb, c)
	// As cmd/apid's openDocs: a fenced commit that rotates a batch privacy token
	// invalidates Python's batch privacy decision cache in Redis.
	docs.OnPrivacyCommits(privacywindow.New(served, clock.System{}, project, "").Invalidate)
	emulator := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	if strings.HasPrefix(c.ID, "entity-pages-") {
		pageSeed(t, raw, &c)
	}
	emulator.seed(t, c.Given.Firestore)
	globalKeys := seedAppKeys(t, rdb, uid, c)
	var credential string
	if strings.HasPrefix(c.ID, "developer-goals-") {
		credential = goalCredential(t, rdb, c)
		globalKeys = append(globalKeys, credential)
	}
	seedReplayRedis(t, rdb, uid, project, c)
	fixed := clock.Fixed{T: c.Given.Clock}
	e := env{Effects: c.Then.Effects, Project: project, Emulator: emulator, Raw: raw, historyPayload: c.Given.HistoryPayload, firebaseName: c.Given.FirebaseName, HistoryRule: c.Given.HistoryRule, IDSeed: c.Given.IDSeed, Objects: c.Given.Objects, Variables: c.Given.Variables, Docs: docs, Redis: served, Clock: fixed, Log: slog.New(slog.DiscardHandler), ProviderCall: onCall}
	configureProviders(t, e, c, uid, raw)
	deps := apitest.Deps{Gate: markerGate{docs}, Limiter: redisLimiter{served}, ActivityHook: activityHook(e), Clock: fixed}
	if supportCase(c.ID) || strings.HasPrefix(c.ID, "dream-cohort-") {
		deps.Auth = supportAuth(t, c)
	} else if firebaseRead {
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	}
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
	before, redisBefore := emulator.dump(t), ownerKeys(ctx, t, rdb, uid, globalKeys...)
	seedPublicMemories(t, rdb, uid, c, redisBefore)
	started := clock.System{}.Now()
	got := httptest.NewRecorder()
	req := request(t, c)
	if strings.HasPrefix(c.ID, "app-notification-") || strings.HasPrefix(c.ID, "app-tasks-") {
		req = integrationRequest(req)
	}
	serve(kit.Handler(), got, req)
	redisAfter := ownerKeys(ctx, t, rdb, uid, globalKeys...)
	if taskIntegrationCase(c.ID) {
		oauthURLState(t, got, rdb, uid, c.ID, redisAfter)
	}
	finished := clock.System{}.Now()
	after := emulator.dump(t)
	taskConnectionID(t, c.ID, uid, after, want)
	if strings.HasPrefix(c.ID, "entity-pages-") {
		revealOffers(t, uid, before, after)
	}
	in := window{started.Add(-2 * time.Second), finished.Add(2 * time.Second)}

	if strings.HasPrefix(c.ID, "app-summary-") {
		checkSummaryHeaders(t, got.Header(), want.Headers)
	}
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
	checkReplayResponse(t, got, want, in, c.ID)
	changes := changed(t, before, after)
	if strings.HasPrefix(id, "chat-data-save-") {
		openSavedText(t, asObject(changes))
		openSavedText(t, want.FirestoreAfter)
	}
	actualDocs, wantDocs := in.mask(changes), normal(t, want.FirestoreAfter)
	if taskCase(id) {
		taskSourceVersions(actualDocs)
		taskSourceVersions(wantDocs)
	}
	actualDocs, wantDocs = opaqueTokens(actionTokens(t, c.ID, actualDocs)), opaqueTokens(actionTokens(t, c.ID, wantDocs))
	if strings.HasPrefix(c.ID, "speakers-delete-") || strings.HasPrefix(c.ID, "speakers-restore-") ||
		strings.HasPrefix(c.ID, "speakers-settings-") || strings.HasPrefix(c.ID, "speakers-shown-") || strings.HasPrefix(c.ID, "speakers-extra-") {
		speakerDocuments(t, uid, actualDocs)
		speakerDocuments(t, caseUID, wantDocs)
	}
	// Keep int64 and float64 distinct after opening compressed fields.
	diffKeyed(t, "document", actualDocs, wantDocs, func(_ *testing.T, a, b any) bool {
		return sameStored(a, b)
	})
	if strings.HasPrefix(c.ID, "convwrite-") {
		checkSignals(t, ctx, rdb, uid, redisAfter, want.RedisChanged)
	}
	redisDiff := redisChanges(t, redisBefore, redisAfter)
	mergeIntakeEffects(t, route, raw, redisDiff)
	if strings.HasPrefix(c.ID, "developer-goals-") {
		goalCacheJSON(t, redisDiff, credential)
		goalCacheJSON(t, want.RedisChanged, credential)
		maskGoalVersion(t, redisDiff, uid)
		maskGoalVersion(t, want.RedisChanged, uid)
	}
	if id == "mutation-item-batch" || strings.HasPrefix(id, "mutation-goal-cache-") {
		// Only the random 16-byte writer ticket varies. Compare its key and TTL.
		maskGoalVersion(t, redisDiff, uid)
		maskGoalVersion(t, want.RedisChanged, uid)
	}
	if strings.HasPrefix(c.ID, "app-notification-") {
		for key, entry := range redisAfter {
			old, persistent := asObject(redisBefore[key])["ttl"].(int64)
			now, expiring := asObject(entry)["ttl"].(int64)
			if persistent && old == -1 && expiring && now >= 0 {
				redisDiff[key] = entry
			}
		}
	}
	if c.When.Path == "/v2/desktop/beta/breakglass" {
		betaCacheJSON(t, redisDiff)
	}
	written := strings.ReplaceAll(compact(t, redisDiff), project, projectMark)
	actual, expected := in.mask(normal(t, json.RawMessage(written))), normal(t, want.RedisChanged)
	if taskCase(id) {
		actual, expected = taskVersions(t, actual), taskVersions(t, expected)
	}
	diffKeyed(t, "redis key", actual, expected, sameRedisEntry)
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
