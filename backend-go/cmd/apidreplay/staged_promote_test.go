package apidreplay

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"regexp"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pipelinehttpstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestScreenAdmission(t *testing.T)     { replayStages(t, "screen-admission") }
func TestTaskCompat(t *testing.T)          { replayStages(t, "task-compat") }
func TestTaskContext(t *testing.T)         { replayStages(t, "task-context") }
func TestCandidateRetry(t *testing.T)      { replayStages(t, "candidate-retry") }
func TestTaskAttribution(t *testing.T)     { replayStages(t, "task-attribution") }
func TestTaskOAuth(t *testing.T)           { replayStages(t, "task-oauth") }
func TestWorkIntents(t *testing.T)         { replayStages(t, "work-intents") }
func TestCandidateAccept(t *testing.T)     { replayStages(t, "candidate-accept") }
func TestCandidateSummary(t *testing.T)    { replayStages(t, "candidate-summary") }
func TestCandidateValidation(t *testing.T) { replayStages(t, "candidate-validation") }
func TestTaskJournal(t *testing.T)         { replayStages(t, "task-journal") }
func TestTaskCanonical(t *testing.T)       { replayStages(t, "task-canonical") }
func TestTaskGoals(t *testing.T)           { replayStages(t, "task-goals") }
func TestTaskPresence(t *testing.T)        { replayStages(t, "task-presence") }
func TestTaskSettings(t *testing.T)        { replayStages(t, "task-settings") }
func TestCandidateCreate(t *testing.T)     { replayStages(t, "candidate-create") }
func TestStagedPromote(t *testing.T)       { replayStages(t, "staged-promote") }
func TestStagedList(t *testing.T)          { replayStages(t, "staged-list") }
func TestStagedWrites(t *testing.T)        { replayStages(t, "staged-writes") }

func replayStages(t *testing.T, name string) {
	t.Helper()
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("requires Firestore emulator")
	}
	rdb := redistest.Open(t, os.Getenv)
	data, err := os.ReadFile("../../parity/port_goldens/tasks/" + name + ".json.gz")
	if err != nil {
		t.Fatal(err)
	}
	reader, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	var cases map[string]json.RawMessage
	if err = json.NewDecoder(reader).Decode(&cases); err != nil {
		t.Fatal(err)
	}
	if err = reader.Close(); err != nil {
		t.Fatal(err)
	}
	delete(cases, "MANIFEST.json")
	if len(cases) == 0 {
		t.Fatal("missing task cases")
	}
	for _, file := range slices.Sorted(maps.Keys(cases)) {
		t.Run(file, func(t *testing.T) { replayTask(t, host, rdb, cases[file]) })
	}
}

func replayTask(t *testing.T, host string, rdb *redisx.Client, raw []byte) {
	t.Helper()
	var c parityCase
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err := decoder.Decode(&c); err != nil {
		t.Fatal(err)
	}
	// Candidate, alias and task IDs incorporate the exact synthetic owner.
	const uid = "uid-test-tasks"
	ctx := t.Context()
	project := "demo-tasks-" + strings.ToLower(rand.Text()[:10])
	var reads atomic.Int64
	meter := docstore.Accounting{Enabled: func(context.Context) bool { return true }, Read: func(_, _, _ string, count int) { reads.Add(int64(count)) }, Write: func(_, _, _ string) {}}
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, meter)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if e := docs.Close(); e != nil {
			t.Error(e)
		}
	})
	docs.OnPrivacyCommits(privacywindow.New(rdb, clock.System{}, project, "").Invalidate)
	emulator := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	emulator.seed(t, c.Given.Firestore)
	t.Cleanup(func() { deleteOwnerKeys(t, rdb, uid) })
	seedJobs(t, rdb, raw, c.Given.Redis)
	prior := ownerKeys(ctx, t, rdb, uid)
	fixed := clock.Fixed{T: c.Given.Clock}
	unit := taskUnit(t, c, raw, env{Docs: docs, Redis: rdb, Clock: fixed})
	kit, err := apitest.Mount(unit, apitest.Deps{Gate: markerGate{docs}, Limiter: redisLimiter{rdb}, Clock: fixed, ActivityHook: activityHook(env{Docs: docs, Redis: rdb, Clock: fixed})})
	if err != nil {
		t.Fatal(err)
	}
	before := emulator.dump(t)
	started := clock.System{}.Now()
	got := httptest.NewRecorder()
	kit.Handler().ServeHTTP(got, request(t, c))
	t.Logf("Firestore reads %d", reads.Load())
	want := c.Then
	if want == nil {
		t.Fatal("missing Python recording")
	}
	body := responseBody(got)
	if strings.Contains(got.Header().Get("Content-Type"), "json") && got.Body.Len() != 0 {
		wire := json.NewDecoder(bytes.NewReader(got.Body.Bytes()))
		wire.UseNumber()
		if err = wire.Decode(&body); err != nil {
			t.Fatal(err)
		}
	}
	after := ownerKeys(ctx, t, rdb, uid)
	if strings.HasPrefix(c.ID, "task-oauth-") && got.Code == 200 && want.Status == 200 {
		matchOAuth(t, rdb, after, asObject(body), asObject(want.Body))
	}
	if got.Code != want.Status || !same(t, body, want.Body) {
		t.Errorf("got %d %s want %d %s", got.Code, got.Body.String(), want.Status, compact(t, want.Body))
	}
	for h, v := range want.Headers {
		if got.Header().Get(h) != v {
			t.Errorf("header %s: got %s want %s", h, got.Header().Get(h), v)
		}
	}
	diffKeyed(t, "document", taskTokens(t, changed(t, before, emulator.dump(t))), taskTokens(t, normal(t, want.FirestoreAfter)), nil)
	in := window{started.Add(-2 * time.Second), clock.System{}.Now().Add(2 * time.Second)}
	changes := redisChanges(t, prior, after)
	masked := strings.ReplaceAll(compact(t, changes), project, projectMark)
	diffKeyed(t, "redis", versions(t, asObject(in.mask(normal(t, json.RawMessage(masked))))), versions(t, want.RedisChanged), sameRedisEntry)
}

func taskTokens(t *testing.T, v any) any {
	t.Helper()
	for path, doc := range asObject(v) {
		if !strings.Contains(path, "/conversations/") {
			continue
		}
		fields := asObject(asObject(doc)["fields"])
		if field, ok := fields["home_source_version"]; ok {
			token, valid := asObject(field)["stringValue"].(string)
			if !valid || !regexp.MustCompile("^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$").MatchString(token) {
				t.Fatal("invalid Home source version")
			}
			fields["home_source_version"] = "<uuid>"
		}
	}
	return opaqueTokens(v)
}

// Match each writer's fresh version and its use in the negative-cache key.
func versions(t *testing.T, entries map[string]any) map[string]any {
	t.Helper()
	encoded := compact(t, entries)
	token := regexp.MustCompile("^[a-f0-9]{32}$")
	for key, v := range entries {
		value, ok := asObject(v)["value"].(string)
		if ok && token.MatchString(value) {
			encoded = strings.ReplaceAll(encoded, value, "<"+key+">")
		}
	}
	var result map[string]any
	if err := json.Unmarshal([]byte(encoded), &result); err != nil {
		t.Fatal(err)
	}
	return result
}

func taskUnit(t *testing.T, c parityCase, raw []byte, e env) apix.Unit {
	t.Helper()
	docs, rdb, fixed := e.Docs, e.Redis, e.Clock
	if strings.HasPrefix(c.ID, "task-callback-") || strings.HasPrefix(c.ID, "task-provider-") || strings.HasPrefix(c.ID, "task-clickup-") || strings.HasPrefix(c.ID, "task-asana-") {
		return directoryReplay(t, raw, e, c)
	}
	if strings.HasPrefix(c.ID, "task-attribution-") {
		return taskintegrations.AttributionUnit(taskintegrationsstore.New(docs, taskintegrationsstore.Subjects{}, nil, nil), fixed)
	}
	if strings.HasPrefix(c.ID, "task-oauth-") {
		return taskintegrations.OAuthUnit(taskintegrationsstore.OAuthStates{Redis: rdb}, fixed, func(key string) string { return c.Given.Variables[key] })
	}
	if strings.HasPrefix(c.ID, "work-intents-") {
		items := actionitemstore.New(docs, rdb, nil, fixed, actionitemstore.Config{})
		return workstreams.IntentUnit(workstreamstore.Intents{Store: workstreamstore.New(docs, fixed, nil), Items: items.Invalidator()})
	}
	if strings.HasPrefix(c.ID, "screen-admission-") {
		s := stagedtaskstore.ScreenStore{DB: docs, Redis: rdb}
		return stagedtasks.ScreenAdmission(s.ScreenEligible, "", "", "")
	}
	if strings.HasPrefix(c.ID, "workstream-detail-") {
		return detailUnit(e)
	}
	if strings.HasPrefix(c.ID, "task-goals-") || strings.HasPrefix(c.ID, "task-canonical-") {
		return goalUnit(t, e)
	}
	if strings.HasPrefix(c.ID, "task-attention-") || strings.HasPrefix(c.ID, "task-journal-") || strings.HasPrefix(c.ID, "task-stream-patch-") {
		return attentionUnit(e, c.Given.Variables)
	}
	if strings.HasPrefix(c.ID, "staged-list-") || strings.HasPrefix(c.ID, "task-compat-") {
		return stagedUnit(t, e)
	}
	if strings.HasPrefix(c.ID, "task-presence-") {
		u := pipelinehttp.Unit(pipelinehttp.Ports{Store: pipelinehttpstore.Store{DB: docs, Redis: rdb}})
		u.Name = "task-presence"
		u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool { return r.Pattern != "/v1/conversations/task-presence" })
		return u
	}
	if strings.HasPrefix(c.ID, "task-settings-") {
		store := taskintegrationsstore.New(docs, nil, nil, nil)
		if c.When.Method == http.MethodGet {
			u, err := taskintegrations.ReadsUnit(store)
			if err != nil {
				t.Fatal(err)
			}
			return u
		}
		return taskintegrations.SettingsUnit(store, fixed)
	}
	s, err := stagedtaskstore.NewResolution(docs, rdb, fixed)
	if err != nil {
		t.Fatal(err)
	}
	items := actionitemstore.New(docs, rdb, nil, fixed, actionitemstore.Config{})
	store := stagedtaskstore.Promoter{ResolutionStore: s, Items: items.Invalidator(),
		EmptyTTL: stagedtaskstore.PromotionTTL(c.Given.Variables["OMI_STAGED_TASK_PROMOTE_EMPTY_CACHE_ENABLED"], c.Given.Variables["OMI_STAGED_PROMOTE_LONG_TTL_ENABLED"]),
	}
	if strings.HasPrefix(c.ID, "task-context-") {
		return taskintegrations.ContextUnit(taskintegrationsstore.New(docs, taskintegrationsstore.Subjects{}, store, nil), fixed)
	}
	unit := stagedtasks.PromotionUnit(store)
	if strings.HasPrefix(c.ID, "staged-writes-") {
		unit = stagedtasks.WritesUnit(store)
	}
	if strings.HasPrefix(c.ID, "candidate-") {
		unit = stagedtasks.CreateUnit(store)
	}
	if strings.HasPrefix(c.ID, "pending-work-") {
		unit = pendingUnit(e, c.Given.Variables)
	}
	return unit
}

// The task corpus uses seed 7 in parity.port_goldens.app.parity_id.
func goalUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	// Three request-scoped IDs precede the goal or progress-event ID.
	n := 3
	id := func() string {
		n++
		b := sha256.Sum256(fmt.Appendf(nil, "parity-id:7:%d", n))
		b[6] = b[6]&0x0f | 0x40
		b[8] = b[8]&0x3f | 0x80
		return hex.EncodeToString(b[:16])
	}
	items := actionitemstore.New(e.Docs, e.Redis, nil, e.Clock, actionitemstore.Config{})
	store := goalstore.New(e.Docs, e.Clock, id, items.Invalidator())
	store.Lists = e.Redis
	unit, err := goals.Unit(store)
	if err != nil {
		t.Fatal(err)
	}
	return unit
}

func stagedUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	unit, err := stagedtasks.Unit(stagedtaskstore.New(e.Docs), e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	s, err := stagedtaskstore.NewResolution(e.Docs, e.Redis, e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	u, err := stagedtasks.WithResolution(unit, s)
	if err != nil {
		t.Fatal(err)
	}
	return u
}

// Require the exact 32 random bytes returned in the URL to identify the Redis row.
// Substitute the recorded random value only after checking the binding.
func matchOAuth(t *testing.T, rdb *redisx.Client, after, got, want map[string]any) {
	t.Helper()
	token := func(body map[string]any) (string, string) {
		link := fmt.Sprint(body["auth_url"])
		u, err := url.Parse(link)
		if err != nil {
			t.Fatal(err)
		}
		value := u.Query().Get("state")
		b, err := base64.RawURLEncoding.Strict().DecodeString(value)
		if err != nil || len(b) != 32 {
			t.Fatal("invalid OAuth state")
		}
		return link, value
	}
	link, actual := token(got)
	_, expected := token(want)
	key := "oauth_state:" + actual
	state := ownerKeys(t.Context(), t, rdb, actual)
	if len(state) != 1 || state[key] == nil {
		t.Fatal("missing callback state")
	}
	t.Cleanup(func() { deleteOwnerKeys(t, rdb, actual) })
	after["oauth_state:"+expected] = state[key]
	got["auth_url"] = strings.Replace(link, actual, expected, 1)
}
