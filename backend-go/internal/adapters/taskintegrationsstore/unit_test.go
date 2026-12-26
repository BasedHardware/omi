package taskintegrationsstore_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const (
	uid  = "uid-test-1"
	root = "users/" + uid + "/"
	base = "/v1/task-intelligence/"
)

type row = map[string]any

type fixture struct {
	t     *testing.T
	bench docstoretest.Bench
	now   time.Time
	http  http.Handler
}

func newFixture(t *testing.T, subjects taskintegrationsstore.SubjectReads, candidates taskintegrationsstore.CandidateWrites) fixture {
	t.Helper()
	b := docstoretest.Open(t)
	gate := emulatorGate{b.Store}
	now := time.Date(2026, time.December, 11, 12, 0, 0, 0, time.UTC)
	store := taskintegrationsstore.New(b.Store, subjects, candidates, nil)
	unit := taskintegrations.Unit(store, clock.Fixed{T: now}, fixtureDevice)
	return fixture{t: t, bench: b, now: now, http: apitest.Handler(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}})}
}

type emulatorGate struct{ docs *docstore.Store }

func (g emulatorGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	marker, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: marker != nil, Status: marker["wipe_status"]}, err
}

func (f fixture) seed(path string, fields row) {
	f.t.Helper()
	if _, err := f.bench.Raw.Doc(path).Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

func (f fixture) get(path string) row {
	f.t.Helper()
	doc, err := f.bench.Raw.Doc(path).Get(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	return doc.Data()
}

func (f fixture) call(method, path string, data row, headers map[string]string, status int) row {
	f.t.Helper()
	w := f.request(method, path, data, headers)
	if w.Code != status {
		f.t.Fatalf("%s %s: got %d %s, want %d", method, path, w.Code, w.Body, status)
	}
	var parsed row
	if err := json.Unmarshal(w.Body.Bytes(), &parsed); err != nil {
		f.t.Fatal(err)
	}
	return parsed
}

func (f fixture) request(method, path string, data row, headers map[string]string) *httptest.ResponseRecorder {
	f.t.Helper()
	content, err := json.Marshal(data)
	if err != nil {
		f.t.Error(err)
	}
	r := httptest.NewRequestWithContext(f.t.Context(), method, path, bytes.NewReader(content))
	r.Header.Set("Content-Type", "application/json")
	r.Header.Set("Authorization", "Bearer "+apitest.TestAdminKey+uid)
	for key, value := range headers {
		r.Header.Set(key, value)
	}
	w := httptest.NewRecorder()
	f.http.ServeHTTP(w, r)
	return w
}

func headers(key string) map[string]string {
	return map[string]string{"Idempotency-Key": key, "X-Account-Generation": "0", "X-App-Platform": " MACOS ", "X-Device-Id-Hash": "ABCDEF12"}
}

func TestStatusReturnsOnlyConnectionStateAndIndependentDefault(t *testing.T) {
	t.Parallel()
	f := newFixture(t, nil, nil)
	f.call("GET", "/v1/task-integrations/default", nil, nil, 200)
	f.seed("users/"+uid, row{"default_task_integration": "unlinked"})
	f.seed(root+"task_integrations/asana", row{"connected": "false", "access_token": "never-in-response", "refresh_token": "canary-two", "workspace_gid": "w1", "project_gid": ""})
	f.seed(root+"task_integrations/todoist", row{"access_token": "canary-three"})
	f.seed("users/another-tenant/task_integrations/private", row{"connected": true})
	got := f.call("GET", "/v1/task-integrations", nil, nil, 200)
	if got["default_app"] != "unlinked" {
		t.Fatalf("default=%v", got["default_app"])
	}
	encoded, err := json.Marshal(got["integrations"])
	if err != nil || string(encoded) != `{"asana":{"app_key":"asana","connected":true,"default_list_id":null,"list_id":null,"project_gid":null,"space_id":null,"team_id":null,"workspace_gid":"w1"},`+
		`"todoist":{"app_key":"todoist","connected":false,"default_list_id":null,"list_id":null,"project_gid":null,"space_id":null,"team_id":null,"workspace_gid":null}}` {
		t.Fatalf("integrations %s: %v", encoded, err)
	}
	if selected := f.call("GET", "/v1/task-integrations/default", nil, nil, 200); selected["default_app"] != "unlinked" {
		t.Fatalf("default response %v", selected)
	}
	f.call("GET", "/v1/task-integrations", nil, map[string]string{"Authorization": ""}, 401)
	f.bench.Mark(t, uid, row{"wipe_status": "completed"})
	f.call("GET", "/v1/task-integrations", nil, nil, 403)
	for _, route := range [][2]string{{"PUT", "/v1/task-integrations/default"}, {"POST", "/v1/task-integrations/asana/tasks"},
		{"GET", "/v2/integrations/asana/callback"}, {"GET", "/v1/what-matters-now"}} {
		if got := f.request(route[0], route[1], nil, nil); got.Code != 404 && got.Code != 405 {
			t.Errorf("%s %s unexpectedly mounted (%d)", route[0], route[1], got.Code)
		}
	}
}

func (f fixture) intervention(kind, id string) row {
	return row{"surface": "suggested", "subject_kind": kind, "subject_id": id,
		"dedupe_key": "dedupe-1", "expires_at": f.now.Add(time.Hour)}
}

func TestInterventionReceiptReplaysAcrossConcurrentRequests(t *testing.T) {
	t.Parallel()
	f := newFixture(t, nil, nil)
	data := f.intervention("task", "task-1")
	f.call("POST", base+"interventions", data, nil, 422)
	wrongGeneration := headers("race")
	wrongGeneration["X-Account-Generation"] = "1"
	f.call("POST", base+"interventions", data, wrongGeneration, 409)
	writes := make(chan *httptest.ResponseRecorder, 2)
	var group sync.WaitGroup
	for range 2 {
		group.Go(func() { writes <- f.request("POST", base+"interventions", data, headers("race")) })
	}
	group.Wait()
	first, second := <-writes, <-writes
	if first.Code != 200 || second.Code != 200 || first.Body.String() != second.Body.String() {
		t.Fatalf("concurrent replay %d %s / %d %s", first.Code, first.Body, second.Code, second.Body)
	}
	replayed := f.call("POST", base+"interventions", data, headers("race"), 200)
	id := taskintegrations.StableID("intervention", uid, "0", "suggested", "race")
	if replayed["intervention_id"] != id || f.get(root + "task_interventions/" + id)["account_generation"] != int64(0) {
		t.Fatalf("invalid receipt: %v", replayed)
	}
	data["dedupe_key"] = "different"
	f.call("POST", base+"interventions", data, headers("race"), 409)
	data["expires_at"] = f.now
	f.call("POST", base+"interventions", data, headers("expired"), 422)
}

func TestDebugScopeExpiryAndMalformedRecords(t *testing.T) {
	t.Parallel()
	f := newFixture(t, nil, nil)
	id := "evaluation-1"
	f.seed(root+"task_recommendation_decisions/"+taskintegrations.StableID("decision", "0", "macos_abcdef12", id), row{
		"account_generation": 0, "evaluation_id": id, "projection": row{
			"evaluation_id": id, "material_version": "material-1", "output_version": "output-1",
			"generated_at": f.now, "expires_at": f.now.Add(time.Hour), "recommendations": []any{},
		}, "decisions": []any{row{"subject_id": "malformed"}},
	})
	path := base + "debug/evaluations/" + id
	f.call("GET", path, nil, headers(""), 404)
	h := headers("")
	h["X-Omi-Debug"] = "yes"
	got := f.call("GET", path+"?device_id=abcdef12", nil, h, 200)
	projection, ok := got["projection"].(map[string]any)
	found, isList := got["decisions"].([]any)
	if !ok || projection["evaluation_id"] != id || !isList || len(found) != 0 {
		t.Fatalf("invalid projection and decisions: %v", got)
	}
	f.call("GET", path+"?device_id=ios_deadbeef", nil, h, 403)
	f.call("GET", path+"?device_id=abcdef12", nil, map[string]string{"X-Omi-Debug": "true"}, 422)
	f.seed(root+"task_intelligence_control/state", row{"account_generation": 1})
	f.call("GET", path, nil, h, 404)
}

func TestFeedbackReplaysCandidateEffectAfterCommit(t *testing.T) {
	t.Parallel()
	peer := &completion{}
	f := newFixture(t, nil, peer)
	intervention := f.call("POST", base+"interventions", f.intervention("task", "task-1"), headers("intervention"), 200)
	data := row{"subject_kind": "task", "subject_id": "task-1", "action": "dismiss",
		"reason": "already_handled", "intervention_id": intervention["intervention_id"]}
	id := taskintegrations.StableID("feedback", uid, "0", "feedback")
	override := root + "task_attention_overrides/" + taskintegrations.StableID("override", uid, "0", "dedupe-1")
	if failed := f.request("POST", base+"feedback", data, headers("feedback")); failed.Code != 500 || failed.Body.String() != "Internal Server Error" {
		t.Fatalf("expected a retryable failure from the Candidate port, got %d %s", failed.Code, failed.Body)
	}
	if doc := f.get(override); doc["feedback_id"] != id || doc["reason"] != "already_handled" {
		t.Fatalf("lost attention override: %v", doc)
	}
	result := f.call("POST", base+"feedback", data, headers("feedback"), 200)
	if result["feedback_id"] != id || result["proposed_completion_candidate_id"] != "candidate-1" ||
		f.get(root + "task_feedback/" + id)["proposed_completion_candidate_id"] != "candidate-1" || peer.calls != 2 ||
		peer.generation != 0 || peer.owner != uid || peer.feedback != id || peer.task != "task-1" {
		t.Fatalf("candidate link failed: %v, peer %+v", result, peer)
	}
	data["subject_id"] = "other-task"
	f.call("POST", base+"feedback", data, headers("feedback"), 409)
}

func TestFeedbackRejectsCandidateOnlyForMatchingAttribution(t *testing.T) {
	t.Parallel()
	peer := &completion{}
	f := newFixture(t, nil, peer)
	intervention := f.call("POST", base+"interventions", f.intervention("candidate", "candidate-1"), headers("intervention"), 200)
	data := row{"subject_kind": "candidate", "subject_id": "candidate-2", "action": "dismiss",
		"reason": "not_mine", "intervention_id": intervention["intervention_id"]}
	f.call("POST", base+"feedback", data, headers("feedback"), 409)
	if peer.rejections != 0 {
		t.Fatal("wrong-subject feedback called the Candidate port")
	}
	data["subject_id"] = "candidate-1"
	for range 2 {
		got := f.call("POST", base+"feedback", data, headers("feedback"), 200)
		if got["proposed_completion"] != false || got["proposed_completion_candidate_id"] != nil {
			t.Fatalf("rejection proposed a completion: %v", got)
		}
	}
	if peer.rejections != 2 || peer.calls != 0 || peer.owner != uid ||
		peer.rejectedID != "candidate-1" || peer.rejectedReason != "not_mine" || peer.generation != 0 {
		t.Fatalf("invalid Candidate rejection calls: %+v", peer)
	}
}

type completion struct {
	calls, rejections          int
	owner, feedback, task      string
	rejectedID, rejectedReason string
	generation                 int64
}

func (c *completion) RejectPending(_ context.Context, call apix.Call, id, reason string, generation int64) error {
	c.rejections++
	c.owner, c.rejectedID, c.rejectedReason, c.generation = call.Tenant(), id, reason, generation
	return nil
}

func (c *completion) CompleteTask(_ context.Context, call apix.Call, task, feedback string, generation int64) (string, error) {
	c.calls++
	c.owner, c.task, c.feedback, c.generation = call.Tenant(), task, feedback, generation
	if c.calls == 1 {
		return "", errors.New("transient Candidate service failure")
	}
	return "candidate-1", nil
}

type subjects struct{}

func (subjects) Candidate(_ *docstore.Tx, _, id string) (taskintegrationsstore.CandidateResult, error) {
	if id == "candidate-1" {
		return taskintegrationsstore.CandidateResult{TaskID: "task-1", WorkstreamID: "open-stream"}, nil
	}
	return taskintegrationsstore.CandidateResult{}, nil
}

func (subjects) TaskWorkstream(_ *docstore.Tx, _, id string) (string, error) {
	if id == "task-1" {
		return "open-stream", nil
	}
	return "", nil
}

func (subjects) ArtifactExists(_ *docstore.Tx, _, workstream, artifact string) (bool, error) {
	return workstream == "open-stream" && artifact == "artifact-1", nil
}

func (subjects) OpenWorkstream(_ *docstore.Tx, owner, id string, generation int64) (bool, error) {
	return owner == uid && id == "open-stream" && generation == 0, nil
}

func TestOutcomeFollowsCandidateTaskWorkstreamAndArtifact(t *testing.T) {
	t.Parallel()
	f := newFixture(t, subjects{}, nil)
	intervention := f.call("POST", base+"interventions", f.intervention("candidate", "candidate-1"), headers("intervene"), 200)
	body := row{"attribution_chain_id": "missing", "subject_kind": "artifact", "subject_id": "artifact-1", "outcome_code": "artifact_delivered"}
	f.call("POST", base+"outcomes", body, headers("outcome"), 404)
	body["attribution_chain_id"] = intervention["attribution_chain_id"]
	body["subject_id"] = "someone-elses-artifact"
	f.call("POST", base+"outcomes", body, headers("outcome"), 409)
	body["subject_id"] = "artifact-1"
	result := f.call("POST", base+"outcomes", body, headers("outcome"), 200)
	replay := f.call("POST", base+"outcomes", body, headers("outcome"), 200)
	if result["outcome_id"] != replay["outcome_id"] || result["occurred_at"] != replay["occurred_at"] {
		t.Fatalf("outcome replay changed: %v / %v", result, replay)
	}
}

func TestSnapshotsStoreBoundDeviceAndRejectOldState(t *testing.T) {
	t.Parallel()
	f := newFixture(t, subjects{}, nil)
	contextURL := base + "context-snapshot"
	data := row{"device_id": "abcdef12", "snapshot_id": "snap-1",
		"generated_at": f.now.Add(-10 * time.Minute), "expires_at": f.now.Add(10 * time.Minute)}
	first := f.call("PUT", contextURL, data, headers("context"), 200)
	if first["snapshot_id"] != "snap-1" || first["replaced"] != false {
		t.Fatalf("first snapshot: %v", first)
	}
	if replay := f.call("PUT", contextURL, data, headers("context"), 200); replay["replaced"] != false {
		t.Fatalf("replay recomputed replacement: %v", replay)
	}
	path := root + "task_context_snapshots/" + taskintegrations.StableID("context", "0", "macos_abcdef12")
	if doc := f.get(path); doc["device_id"] != "macos_abcdef12" {
		t.Fatalf("uncanonical device: %v", doc)
	}
	data["snapshot_id"] = "changed-same-time"
	f.call("PUT", contextURL, data, headers("other"), 409)
	data["generated_at"] = f.now.Add(-20 * time.Minute)
	f.call("PUT", contextURL, data, headers("other"), 409)
	data["generated_at"] = f.now
	f.seed(root+"task_snapshot_receipts/expired", row{"expires_at": f.now})
	if updated := f.call("PUT", contextURL, data, headers("other"), 200); updated["replaced"] != true {
		t.Fatalf("snapshot was not replaced: %v", updated)
	}
	if f.bench.Exists(t, root+"task_snapshot_receipts/expired") {
		t.Fatal("expired snapshot receipt survived cleanup")
	}
	loop := row{"owner": "other-user", "device_id": "abcdef12", "runtime_id": "runtime-1", "workstream_id": "open-stream",
		"conversation_id": "conv-1", "context_packet_version": "packet-1", "generated_at": f.now, "expires_at": f.now.Add(time.Minute)}
	loopURL := base + "open-loop-snapshot"
	f.call("PUT", loopURL, loop, headers("loop"), 422)
	loop["owner"], loop["workstream_id"] = uid, "closed-stream"
	f.call("PUT", loopURL, loop, headers("loop"), 422)
	loop["workstream_id"] = "open-stream"
	saved := f.call("PUT", loopURL, loop, headers("loop"), 200)
	if id := taskintegrations.StableID("loop-snapshot", "0", "macos_abcdef12", "runtime-1", "open-stream"); saved["snapshot_id"] != id {
		t.Fatalf("loop snapshot returned %v", saved)
	}
}

func TestUnitRejectsMalformedIngressBeforeStorage(t *testing.T) {
	t.Parallel()
	store := taskintegrationsstore.New(nil, nil, nil, nil)
	unit := taskintegrations.Unit(store, clock.Fixed{}, nil)
	h := apitest.Handler(unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	r := httptest.NewRequestWithContext(t.Context(), "POST", base+"interventions", strings.NewReader(`{"surface":"suggested","secret":"extra"}`))
	r.Header.Set("Authorization", "Bearer "+apitest.TestAdminKey+uid)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != 422 || !strings.Contains(w.Body.String(), "extra_forbidden") || !strings.Contains(w.Body.String(), "Idempotency-Key") {
		t.Fatalf("invalid ingress returned %d %s", w.Code, w.Body)
	}
}

func TestOutcomeNeedsOnlyOwnedChainForDirectTask(t *testing.T) {
	t.Parallel()
	f := newFixture(t, nil, nil)
	body := row{"attribution_chain_id": "chain", "subject_kind": "task", "subject_id": "task-1", "outcome_code": "task_completed"}
	source := row{"attribution_chain_id": "chain", "subject_kind": "task", "subject_id": "task-1", "account_generation": 0}
	f.seed("users/other/task_interventions/source", source)
	f.call("POST", base+"outcomes", body, headers("same"), 404)
	f.seed(root+"task_interventions/source", source)
	// A direct match must succeed without a task or workstream lookup.
	f.call("POST", base+"outcomes", body, headers("same"), 200)
	f.call("POST", base+"outcomes", body, headers("same"), 200)
}

type rotatingPeer struct {
	completion
	rotate func()
}

func (p *rotatingPeer) CompleteTask(context.Context, apix.Call, string, string, int64) (string, error) {
	p.rotate()
	return "candidate-1", nil
}

func TestFeedbackGenerationChangedAfterCommit(t *testing.T) {
	t.Parallel()
	peer := &rotatingPeer{}
	f := newFixture(t, nil, peer)
	peer.rotate = func() { f.seed(root+"task_intelligence_control/state", row{"account_generation": 1}) }
	intervention := f.call("POST", base+"interventions", f.intervention("task", "task-1"), headers("source"), 200)
	data := row{"subject_kind": "task", "subject_id": "task-1", "action": "dismiss", "reason": "already_handled", "intervention_id": intervention["intervention_id"]}
	got := f.call("POST", base+"feedback", data, headers("first"), 409)
	if got["detail"] != "Recommendation generation mismatch." {
		t.Fatalf("after commit: %v", got)
	}
	id := taskintegrations.StableID("feedback", uid, "0", "first")
	if f.get(root + "task_feedback/" + id)["proposed_completion_candidate_id"] != nil {
		t.Fatal("linked across generations")
	}
	if retry := f.call("POST", base+"feedback", data, headers("first"), 409); retry["detail"] != "account generation mismatch" {
		t.Fatalf("before commit: %v", retry)
	}
}

func TestOpenLoopRequiresCanonicalOwnedStream(t *testing.T) {
	t.Parallel()
	f := newFixture(t, taskintegrationsstore.StagingSubjects{}, nil)
	body := row{"owner": uid, "device_id": "abcdef12", "runtime_id": "runtime", "workstream_id": "stream", "conversation_id": "conv", "context_packet_version": "packet", "generated_at": f.now, "expires_at": f.now.Add(time.Hour)}
	stream := row{"workstream_id": "stream", "title": "Title", "objective": "Objective", "status": "open", "created_at": f.now, "updated_at": f.now}
	path := base + "open-loop-snapshot"
	f.seed("users/other/workstreams/stream", stream)
	f.call("PUT", path, body, headers("same"), 422)
	f.seed(root+"workstreams/stream", row{"status": "open"})
	f.call("PUT", path, body, headers("same"), 422)
	stream["account_generation"] = 1
	f.seed(root+"workstreams/stream", stream)
	f.call("PUT", path, body, headers("same"), 422)
	stream["account_generation"] = 0
	f.seed(root+"workstreams/stream", stream)
	f.call("PUT", path, body, headers("same"), 200)
}

func TestSnapshotCleanupBoundAndTenant(t *testing.T) {
	t.Parallel()
	f := newFixture(t, nil, nil)
	for i := range 51 {
		f.seed(root+"task_snapshot_receipts/old-"+strconv.Itoa(i), row{"expires_at": f.now})
	}
	other := "users/other/task_snapshot_receipts/old"
	f.seed(other, row{"expires_at": f.now})
	body := row{"device_id": "abcdef12", "snapshot_id": "first", "generated_at": f.now, "expires_at": f.now.Add(time.Hour)}
	f.call("PUT", base+"context-snapshot", body, headers("same"), 200)
	remaining, err := f.bench.Raw.Collection(root + "task_snapshot_receipts").Documents(t.Context()).GetAll()
	if err != nil || len(remaining) != 2 || !f.bench.Exists(t, other) {
		t.Fatalf("want one expired and one live receipt, got %d, err=%v", len(remaining), err)
	}
}

func TestFastAPIValidationOrderAndBounds(t *testing.T) {
	t.Parallel()
	f := newFixture(t, nil, nil)
	h := headers(strings.Repeat("k", 513))
	h["X-Account-Generation"] = "-1"
	body := f.intervention("task", strings.Repeat("a", 129))
	body["expires_at"] = "2026-12-11T12:00:00"
	got := f.call("POST", base+"interventions", body, h, 422)
	assertIssues(t, got, "String should have at most 512 characters", "Input should be greater than or equal to 0", "String should have at most 128 characters", "Input should have timezone info")
	h["X-Omi-Debug"] = "maybe"
	assertIssues(t, f.call("GET", base+"debug/evaluations/e?device_id=", nil, h, 422), "String should have at least 1 character", "Input should be a valid boolean, unable to interpret input")
	h = headers(strings.Repeat("k", 512))
	h["X-Account-Generation"] = "0_0"
	got = f.call("POST", base+"interventions", f.intervention("task", strings.Repeat("x", 128)), h, 200)
	if items, ok := got["evidence_refs"].([]any); !ok || len(items) != 0 {
		t.Fatalf("expected empty evidence array, got %v", got)
	}
}

func assertIssues(t *testing.T, got row, want ...string) {
	t.Helper()
	issues, ok := got["detail"].([]any)
	if !ok || len(issues) != len(want) {
		t.Fatalf("issues: %v", got)
	}
	for i, msg := range want {
		item, ok := issues[i].(row)
		if !ok || item["msg"] != msg {
			t.Fatalf("issue %d: %v, want %s", i, issues[i], msg)
		}
	}
}

func fixtureDevice(platform, hash string) string {
	platform = strings.ToLower(strings.TrimSpace(platform))
	hash = strings.ToLower(strings.TrimSpace(hash))
	switch platform {
	case "android", "ios", "linux", "macos", "web", "windows":
	default:
		return ""
	}
	if len(hash) != 8 || strings.Trim(hash, "0123456789abcdef") != "" {
		return ""
	}
	return platform + "_" + hash
}
