package main

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/llmgateway"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const batchHandlerURL = "https://fixture.run.app/v2/enrichment/run"

type batchProof struct {
	posts, gets, hints atomic.Int32
	key, hint          atomic.Value
	suffix             string
	fixture            string
	lost, transient    bool
	race               func()
	start              time.Time
}

func (p *batchProof) serve(t *testing.T) http.HandlerFunc {
	t.Helper()
	return func(w http.ResponseWriter, r *http.Request) {
		const endpoint = "/v1/chat/completions/operations-v2"
		key := r.Header.Get("X-Omi-Request-Id")
		switch {
		case strings.Contains(r.URL.Path, "/queues/fixture/tasks"):
			var call cloudtasks.CreateTaskRequest
			if json.NewDecoder(r.Body).Decode(&call) != nil || call.Task == nil || call.Task.HttpRequest == nil || call.Task.HttpRequest.Url != batchHandlerURL {
				t.Error("missing effects hint")
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			raw, err := base64.StdEncoding.DecodeString(call.Task.HttpRequest.Body)
			var payload map[string]string
			if err != nil || json.Unmarshal(raw, &payload) != nil || payload["kind"] != "sync_reprocess" || !strings.HasSuffix(call.Task.Name, "/sr-"+payload["key"]+"-"+payload["task_token"]+p.suffix) {
				t.Error("bad named wake")
			}
			p.hints.Add(1)
			p.hint.Store(payload["key"] + ":" + payload["task_token"])
			if _, err = w.Write([]byte("{}")); err != nil {
				t.Error(err)
			}
			return
		case r.Method == http.MethodPost && r.URL.Path == endpoint:
			if key == "" || key != r.Header.Get("Idempotency-Key") || r.Header.Get("X-Omi-Notes-Daily-Usage") != "gateway" {
				t.Error("unkeyed or unaccounted notes")
			}
			checkFundedPrompt(t, r, p.start, p.fixture)
			p.posts.Add(1)
			p.key.Store(key)
			if p.race != nil {
				p.race()
			}
			if p.lost {
				panic(http.ErrAbortHandler)
			}
		case r.Method == http.MethodGet && r.URL.Path == endpoint+"/"+key && key != "" && p.posts.Load() == 0:
			p.gets.Add(1)
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusNotFound)
			if _, err := w.Write([]byte(`{"error":{"code":"idempotency_not_found","message":"absent"}}`)); err != nil {
				t.Error(err)
			}
			return
		case r.Method == http.MethodGet && r.URL.Path == endpoint+"/"+key && key == p.key.Load():
			p.gets.Add(1)
		default:
			t.Error("unexpected request", r.URL.Path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		w.Header().Set("X-Omi-Notes-Daily-Usage", "gateway")
		w.Header().Set("X-Omi-Idempotency-Key", key)
		if _, err := w.Write([]byte(`{"choices":[{"message":{"content":"{\"title\":\"Amber sample\",\"overview\":\"Ship on Tuesday.\",\"sections\":[],\"action_items\":[{\"description\":\"Ship sample\",\"due_at\":\"in 3 days\",\"due_words\":\"on Tuesday\",\"source_segment_ids\":[\"s0\",\"fake\"]}]}"}}]}`)); err != nil {
			t.Error(err)
		}
	}
}

func batchWorker(t *testing.T, db docstoretest.Bench, p *batchProof, now time.Time) (*sessionRuntime, map[string]queue.Handler) {
	t.Helper()
	server := httptest.NewServer(p.serve(t))
	t.Cleanup(server.Close)
	tasks, err := cloudtasks.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	client, err := llmgateway.New(llmgateway.Config{BaseURL: server.URL, ServiceToken: "fixture-token", Timeout: 3 * time.Second}, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	out := batchfollow.SessionOutbox{Docs: db.Store, Tasks: &batchfollow.NamedTasks{Client: tasks, Project: "test", Location: "region"}}
	out.Policy.Default = batchfollow.Dispatch{Queue: "fixture", Handler: batchHandlerURL, Audience: batchHandlerURL, InvokerSA: "fixture@example.test"}
	runtime := &sessionRuntime{writer: batchconv.SessionWriter{Docs: db.Store, Clock: clock.Fixed{T: now}}, outbox: out}
	return runtime, batchProfile(batchFixtureProfile).bind(runtime, finalizationRuntime{gateway: client}, 500)
}

func batchFixtureProfile(context.Context, queue.Guarded, finalization.Ref) (string, error) {
	return "Alex", nil
}

func batchSource(now time.Time, lane string) map[string]any {
	row := map[string]any{"id": "fixture-sync", "uid": "fixture-owner17", "status": "processing", "source": "omi", "language": "en", "data_protection_level": "standard",
		"started_at": now.Add(-time.Minute), "created_at": now.Add(-time.Minute), "finished_at": now, "has_content": true,
		"private_cloud_sync_enabled": true, "sync_content_revision": int64(1), "sync_batch_session_id": "fixture-session", "sync_batch_session_revision": int64(1),
		"summary_title_provenance": "server_minimum", "structured": map[string]any{"title": "Stand-in", "title_provenance": "server_minimum"},
		"transcript_segments": []map[string]any{{"id": "s0", "text": "We agreed to ship the amber sample on Tuesday.", "speaker_id": 3, "is_user": false, "start": 0, "end": 1}}}
	if lane != "" {
		row["record_lane_owner"] = lane
	}
	return row
}

func TestBatchEnrichment(t *testing.T) {
	if (&sessionRuntime{}).summaryOutbox(nil).Submit != nil {
		t.Fatal("installed native session route")
	}
	for _, name := range []string{"batch_live_v1", "batch_sync_v1", "session", "lost", "repair", "edit", "privacy", "lease", "custom_stt", "other_session", "named_speaker", "byok", "restricted", "migrating", "rotated", "early", "rollback"} {
		t.Run(name, func(t *testing.T) { runBatchProof(t, name) })
	}
}

func runBatchProof(t *testing.T, name string) {
	t.Helper()
	ctx := t.Context()
	now := time.Now().UTC().Truncate(time.Second)
	var reads, writes atomic.Int32
	db := docstoretest.OpenAccounted(t, docstore.Accounting{Enabled: func(context.Context) bool { return true }, Read: func(_, _, _ string, n int) { reads.Add(int32(n)) }, Write: func(_, _, _ string) { writes.Add(1) }})
	h := queuetest.Open(t, queuetest.Policy(), batchProfile(batchFixtureProfile).kinds()...)
	s := session.Session{UID: "fixture-owner17", ID: "fixture-session", ConversationID: "fixture-sync", Revision: 1, Flushed: 1}
	if name == "session" {
		s.ConversationID = s.ID
	}
	ref := finalization.Ref{Owner: s.UID, ID: s.ConversationID}
	source := db.Raw.Doc("users/" + s.UID + "/conversations/" + s.ConversationID)
	outbox := "sync_reprocess_outbox/" + fmt.Sprintf("%x", sha256.Sum256([]byte(s.UID+"\x00"+s.ConversationID)))
	lane := "batch_live_v1"
	if name == "batch_sync_v1" {
		lane = name
	}
	if name == "session" {
		lane = ""
	}
	seed := batchSource(now, lane)
	seed["id"] = s.ConversationID
	seed["client_platform"], seed["has_photos"] = "ios", false
	segments, ok := seed["transcript_segments"].([]map[string]any)
	if !ok {
		t.Fatal("bad source fixture")
	}
	segment := segments[0]
	segment["text"], segment["end"] = "Remind me to ship the amber sample on Tuesday and send the final report to our design team.", 35
	if name == "named_speaker" {
		seed["transcript_segments"] = []map[string]any{{"id": "s0", "text": "Hello", "person_id": "fixture", "speaker_id": 3}}
	}
	if name == "custom_stt" {
		seed["uses_custom_stt"] = true
	}
	if name == "other_session" {
		seed["sync_batch_session_id"] = "other"
	}
	account := fundedUser(now)
	refused := seedBatchAuthority(t, name, db, s, account, seed, segment)
	switch name {
	case "byok":
		account["byok"] = map[string]any{"active": true, "last_seen_at": now}
	case "restricted":
		account["data_protection_level"] = "e2ee"
	case "migrating":
		account["migration_status"] = map[string]any{}
	case "named_speaker":
		previous := map[string]any{"version": 1, "go_batch_version": 1, "go_batch_notes_key": "prior", "wake_generation": 3, "lease_until": 0}
		if _, err := db.Raw.Doc(outbox).Set(ctx, previous); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := db.Raw.Doc("users/"+s.UID).Set(ctx, account); err != nil {
		t.Fatal(err)
	}
	if _, err := source.Set(ctx, seed); err != nil {
		t.Fatal(err)
	}
	p := &batchProof{lost: name == "lost" || strings.HasPrefix(name, "authority_cached"), transient: name == "authority_transient", start: now.Add(-time.Minute)}
	p.fixture = "python"
	if name == "authority_substantial" {
		p.fixture = "substantial"
	}
	if name == "named_speaker" {
		p.suffix = "-repair-3"
	}
	runtime, handlers := batchWorker(t, db, p, now)
	if strings.HasPrefix(name, "authority_") {
		runtime.nativeSummary.resolve = testBatchAuthorities(t, name, s, db, account).resolve
	}
	err := h.Store.Tenant(ctx, s.UID, func(scope *queue.Scope) error {
		return scope.WithEnqueue(ctx, func(a queue.Admitting, enqueue func(queue.NewJob) (queue.Job, error)) error {
			_, submitErr := runtime.summaryOutbox(enqueue).EnqueueSession(ctx, a, s, now)
			return submitErr
		})
	})
	if err != nil {
		t.Fatal(err)
	}
	wakeDoc, err := db.Raw.Doc(outbox).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	wake := finalization.BatchWake{Session: s.ID, Revision: s.Revision}
	var valid bool
	wake.Token, valid = wakeDoc.Data()["task_token"].(string)
	if !valid {
		t.Fatal("missing token")
	}
	wake.Version, valid = wakeDoc.Data()["version"].(int64)
	if !valid {
		t.Fatal("missing version")
	}
	job, err := wake.Job(ref)
	if err != nil {
		t.Fatal(err)
	}
	switch name {
	case "rotated", "early":
		row := wakeDoc.Data()
		if name == "rotated" {
			row["task_token"] = strings.Repeat("e", 32)
		} else {
			row["due_at"] = now.Add(time.Minute).Unix()
		}
		if _, e := db.Raw.Doc(outbox).Set(ctx, row); e != nil {
			t.Fatal(e)
		}
	case "rollback":
		runtime.nativeSummary.basisPoints = 0
	case "authority_cached_renewal", "authority_cached_consent":
		p.race = func() {
			if name == "authority_cached_renewal" {
				account["stripe_renewal_state"] = map[string]any{"cancel_at_period_end": true}
			} else {
				account["private_cloud_sync_enabled"] = false
			}
			if _, updateErr := db.Raw.Doc("users/"+s.UID).Set(ctx, account); updateErr != nil {
				t.Error(updateErr)
			}
		}
	case "authority_cached":
		p.race = func() {
			if _, meetingErr := db.Raw.Doc("users/"+s.UID+"/meetings/new").Set(ctx, map[string]any{"id": "new"}); meetingErr != nil {
				t.Error(meetingErr)
			}
		}
	case "repair":
		p.race = func() {
			current, readErr := db.Raw.Doc(outbox).Get(ctx)
			if readErr != nil {
				t.Error(readErr)
				return
			}
			row := current.Data()
			row["task_token"] = strings.Repeat("a", 32)
			if _, e := db.Raw.Doc(outbox).Set(ctx, row); e != nil {
				t.Error(e)
			}
		}
	case "edit":
		p.race = func() {
			seed["sync_content_revision"] = int64(2)
			if _, e := source.Set(ctx, seed); e != nil {
				t.Error(e)
			}
		}
	case "privacy":
		p.race = func() {
			if _, e := db.Raw.Doc(fmt.Sprintf("batch_pipeline_privacy/%x", sha256.Sum256([]byte(s.UID)))).Set(ctx, map[string]any{"generation": 1}); e != nil {
				t.Error(e)
			}
		}
	case "lease":
		p.race = func() {
			row := wakeDoc.Data()
			row["owner"] = "other"
			if _, e := db.Raw.Doc(outbox).Set(ctx, row); e != nil {
				t.Error(e)
			}
		}
	}
	reads.Store(0)
	writes.Store(0)
	h.Start(handlers)
	if name == "early" {
		result := h.Until(job.Key, "waiting for its original deadline", func(j queue.Job) bool { return j.State == queue.StateWaiting })
		if result.Attempts != 0 || p.posts.Load() != 0 || p.hints.Load() != 0 || reads.Load() != 2 || writes.Load() != 0 {
			t.Fatalf("early wake spent an attempt, read content or started work: %+v", result)
		}
		return
	}
	result := h.Settled(job.Key)
	if name == "rotated" || name == "rollback" {
		if reads.Load() != 2 || writes.Load() != 0 || p.posts.Load() != 0 {
			t.Fatal("unreserved wake must stop before account and content")
		}
		if name == "rotated" && (*result.Outcome != queue.TerminalFenced || p.hints.Load() != 0) {
			t.Fatal("stale token was reissued")
		}
		if name == "rollback" && (*result.Outcome != queue.TerminalSuccess || p.hints.Load() != 1 || p.hint.Load() != fmt.Sprint(wakeDoc.Ref.ID, ":", wake.Token)) {
			t.Fatal("rollback must reissue the original unpaid wake")
		}
		return
	}
	src, err := source.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	receipt, err := db.Raw.Doc(outbox).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("result=%v reason=%v posts=%d gets=%d hints=%d reads=%d writes=%d", *result.Outcome, result.Reason, p.posts.Load(), p.gets.Load(), p.hints.Load(), reads.Load(), writes.Load())
	if name == "named_speaker" && (wake.Version != 2 || receipt.Data()["go_batch_notes_key"] != "prior") {
		t.Fatal("an older reservation must survive handback of a newer wake")
	}
	if name == "byok" || name == "restricted" || name == "migrating" {
		if reads.Load() != 3 {
			t.Fatal("account refusal must precede the protected source read")
		}
	}
	if refused || name == "named_speaker" || name == "custom_stt" || name == "byok" || name == "restricted" || name == "migrating" {
		if p.posts.Load() != 0 || p.hints.Load() != 1 || p.hint.Load() != fmt.Sprint(wakeDoc.Ref.ID, ":", wake.Token) || writes.Load() != 0 || *result.Outcome != queue.TerminalSuccess {
			t.Fatal("unsupported profile must reissue the original unpaid wake")
		}
		return
	}
	if strings.HasPrefix(name, "authority_revoked_") {
		if result.State != queue.StateParked || p.posts.Load() != 0 || p.hints.Load() != 0 || receipt.Data()["go_batch_notes_key"] == nil {
			t.Fatal("revoked reservation escaped its keyed recovery fence")
		}
		return
	}
	if name == "authority_cached_renewal" && p.gets.Load() == 0 || name == "authority_cached_consent" && p.gets.Load() != 0 {
		t.Fatal("keyed lookup must precede billing but follow cloud consent")
	}
	if name == "edit" || name == "privacy" || name == "authority_cached_renewal" || name == "authority_cached_consent" {
		if result.State != queue.StateParked || receipt.Data()["go_batch_notes_key"] != p.key.Load() {
			t.Fatal("reserved operation needs a keyed redrive")
		}
	}
	if p.race != nil && name != "repair" && name != "authority_cached" || name == "other_session" {
		var want int32
		if p.race != nil {
			want = 1
		}
		if p.posts.Load() != want || p.hints.Load() != 0 || src.Data()["summary_completed_at"] != nil || receipt.Data()["dormant"] == true || *result.Outcome == queue.TerminalSuccess {
			t.Fatal("unauthorized work or partial publish")
		}
		return
	}
	if p.transient && p.gets.Load() < 2 {
		t.Fatal("authority lookup failure did not retry the keyed operation")
	}
	if *result.Outcome != queue.TerminalSuccess || p.posts.Load() != 1 || p.hints.Load() != 1 || (p.gets.Load() == 1) != (p.lost || name == "repair") {
		t.Fatalf("delivery failed, receipt=%+v", receipt.Data())
	}
	if src.Data()["summary_completed_at"] == nil || src.Data()["status"] != "completed" || src.Data()["finalization_engine"] != nil || receipt.Data()["summary_seen"] != true || receipt.Data()["dormant"] != true || receipt.Data()["go_batch_notes_key"] != nil {
		t.Fatal("incomplete atomic settlement")
	}
	if !p.lost && !p.transient && name != "repair" {
		checkBatchBudget(t, src.Data(), reads.Load(), writes.Load(), p.fixture)
	}
	id := fmt.Sprintf("%x", sha256.Sum256([]byte(s.UID+"\x00"+s.ConversationID+"\x00effects")))
	effect, err := db.Raw.Doc("sync_reprocess_outbox/" + id).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	row := effect.Data()
	if row["effects_only"] != true || row["go_eager_revision"] != int64(1) || row["go_eager_version"] != row["version"] || p.hint.Load() != fmt.Sprint(id, ":", row["task_token"]) {
		t.Fatal("unbound effects wake")
	}
}

func checkBatchBudget(t *testing.T, source map[string]any, reads, writes int32, fixture string) {
	t.Helper()
	type cost struct {
		Reads    int32  `json:"reads"`
		Writes   int32  `json:"writes"`
		Title    string `json:"title"`
		Overview string `json:"overview"`
	}
	var batch, gateway map[string]cost
	for name, dst := range map[string]*map[string]cost{"authority": &batch, "gateway": &gateway} {
		data, err := os.ReadFile("../../internal/adapters/finalizationdocs/testdata/enrichment_" + name + ".json")
		if err != nil {
			t.Fatal(err)
		}
		if err = json.Unmarshal(data, dst); err != nil {
			t.Fatal(err)
		}
	}
	python, effects := batch[fixture], batch["effects"]
	wantReads := int32(28)
	if fixture == "substantial" {
		effects = batch["substantial_effects"]
		wantReads++ // No has_photos marker. Prove the subcollection is empty.
	}
	structured, ok := source["structured"].(map[string]any)
	if !ok || structured["title"] != python.Title || structured["overview"] != python.Overview || source["summary_title_provenance"] != "generated" || source["summary_output_present"] != true {
		t.Fatalf("notes differ from Python: %+v", structured)
	}
	tasks, ok := structured["action_items"].([]any)
	if !ok || len(tasks) != 1 {
		t.Fatalf("task lost: %+v", structured["action_items"])
	}
	task, ok := tasks[0].(map[string]any)
	if !ok {
		t.Fatal("unreadable task")
	}
	if due, ok := task["due_at"].(time.Time); !ok || due.UTC().Format("15:04") != "09:00" {
		t.Fatalf("the spoken day did not reach the saved row: %+v", task)
	}
	gotR, gotW := reads+gateway["v2"].Reads+effects.Reads, writes+gateway["v2"].Writes+effects.Writes
	maxR, maxW := python.Reads+gateway["python"].Reads, python.Writes+gateway["python"].Writes
	if reads != wantReads || writes != 6 || gotR > maxR || gotW > maxW {
		t.Fatalf("batch %dR/%dW, Python %dR/%dW", gotR, gotW, maxR, maxW)
	}
}
