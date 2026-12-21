package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncfinalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// A seeded Go intent exercises the existing paid worker without switching
// admission, discharging a Python outbox row or calling the retired receiver.
func TestEnrichmentManagedNotesRecovery(t *testing.T) {
	var oracle struct {
		Model string `json:"model"`
		Hash  string `json:"system_sha256"`
		Cases map[string]struct {
			Started time.Time `json:"started_at"`
			User    string    `json:"user"`
		} `json:"cases"`
	}
	data, err := os.ReadFile("../../internal/adapters/syncfinalization/testdata/enrichment_notes.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &oracle); err != nil {
		t.Fatal(err)
	}
	data, err = os.ReadFile("../../internal/adapters/syncfinalization/testdata/enrichment_source.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &oracle); err != nil {
		t.Fatal(err)
	}
	basic := oracle.Cases["basic"]
	ref := finalization.Ref{Owner: "fixture-owner", ID: "fixture-sync"}
	jobID := finalization.JobID(ref, 1)
	var reads, writes atomic.Int32
	bench := docstoretest.OpenAccounted(t, docstore.Accounting{Enabled: func(context.Context) bool { return true },
		Read: func(_, _, _ string, n int) { reads.Add(int32(n)) }, Write: func(_, _, _ string) { writes.Add(1) }})
	h := queuetest.Open(t, queuetest.Policy(), workerdKinds()...)
	doc := bench.Raw.Doc("users/" + ref.Owner + "/conversations/" + ref.ID)
	speech := "We agreed to ship the amber sample on Tuesday."
	if _, err = doc.Set(t.Context(), map[string]any{
		"status": "processing", "finalization_engine": "go", "finalization_owner_epoch": int64(1),
		"finalization_job_id": jobID, "finalization_revision": int64(1), "sync_content_revision": int64(1),
		"summary_title_provenance": "server_minimum", "structured": map[string]any{"title": "Stand-in"},
		"transcript_segments": []map[string]any{{"id": "s0", "text": speech, "speaker_id": 3}},
	}); err != nil {
		t.Fatal(err)
	}
	if _, err = bench.Raw.Doc("conversation_finalization_jobs/"+jobID).Set(t.Context(), map[string]any{
		"status": "queued", "schema_version": int64(1), "finalization_engine": "go", "finalization_owner_epoch": int64(1),
		"uid": ref.Owner, "conversation_id": ref.ID, "finalization_revision": int64(1), "processing_trigger": "sync_update",
	}); err != nil {
		t.Fatal(err)
	}

	effects := syntheticEffects{}
	family := &finalization.Service{Queue: h.Store, Meeting: effects, Effects: effects, Targets: effects, Batch: effects, Integrations: effects}
	wireFinalizationDocuments(family, finalizationdocs.Store{Docs: bench.Store, Clock: clock.System{}, SyncOnly: true}, nil, true)
	family.NotesPrompt = syncfinalization.TextNotes{Profile: syncfinalization.TextProfile, Ref: ref, SyncRevision: 1,
		Clock: clock.Fixed{T: basic.Started}, StartedAt: basic.Started, Timezone: "UTC", Language: "en", ResponseLanguage: "en"}
	var posts, gets atomic.Int32
	var posted atomic.Value
	const endpoint = "/v1/chat/completions/operations"
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		key := r.Header.Get("X-Omi-Request-Id")
		if key == "" || r.Header.Get("Authorization") != "Bearer fixture-token" || r.Header.Get("X-Omi-User-Uid") != ref.Owner || r.Header.Get("X-Omi-Service-Caller") != "backend" {
			t.Error("incorrect gateway identity")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		switch {
		case r.Method == http.MethodPost && r.URL.Path == endpoint:
			posts.Add(1)
			var body struct {
				Model    string `json:"model"`
				Messages []struct {
					Role    string `json:"role"`
					Content string `json:"content"`
				} `json:"messages"`
				Stream   bool              `json:"stream"`
				Metadata map[string]string `json:"metadata"`
			}
			if json.NewDecoder(r.Body).Decode(&body) != nil || body.Model != oracle.Model || body.Stream ||
				body.Metadata["omi_feature"] != "conv_structure" || r.Header.Get("Idempotency-Key") != key ||
				len(body.Messages) != 2 || body.Messages[0].Role != "system" || fmt.Sprintf("%x", sha256.Sum256([]byte(body.Messages[0].Content))) != oracle.Hash ||
				body.Messages[1].Role != "user" || body.Messages[1].Content != basic.User {
				t.Error("wire differs from managed one-shot oracle")
			}
			job, readErr := h.Store.Get(r.Context(), jobID)
			if readErr != nil || job.Step != finalization.StepNotes || !strings.Contains(string(job.Checkpoint), key) ||
				!strings.Contains(string(job.Checkpoint), "notes:serving-text-v1:") || strings.Contains(string(job.Checkpoint), speech) {
				t.Error("missing or unsafe pre-submit checkpoint")
			}
			posted.Store(key)
			panic(http.ErrAbortHandler)
		case r.Method == http.MethodGet && r.URL.Path == endpoint+"/"+key && posted.Load() == key:
			gets.Add(1)
			w.Header().Set("X-Omi-Idempotency-Key", key)
			if _, writeErr := w.Write([]byte(`{"choices":[{"message":{"content":"{\"title\":\"Amber sample\",\"overview\":\"Ship on Tuesday.\",\"sections\":[],\"action_items\":[{\"description\":\"Ship sample\",\"source_segment_ids\":[\"s0\",\"fake\"]}]}"}}]}`)); writeErr != nil {
				t.Error(writeErr)
			}
		default:
			t.Error("unexpected gateway path or operation")
			w.WriteHeader(http.StatusBadRequest)
		}
	}))
	defer server.Close()
	bindGatewayFixture(t, &finalizationRuntime{family: family}, server.URL, clock.System{})
	if _, err = family.Dispatch(t.Context(), finalization.Intent{Ref: ref, JobID: jobID, Revision: 1, Trigger: rules.SyncUpdate}); err != nil {
		t.Fatal(err)
	}
	h.Start(workerdHandlers(family))
	settled := h.Settled(jobID)
	if settled.Outcome == nil || *settled.Outcome != queue.TerminalSuccess || posts.Load() != 1 || gets.Load() != 1 {
		t.Fatalf("lost response: outcome=%v posts=%d gets=%d reason=%v", settled.Outcome, posts.Load(), gets.Load(), settled.Reason)
	}
	snapshot, err := doc.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if overview, readErr := snapshot.DataAt("structured.overview"); readErr != nil || overview != "Ship on Tuesday." {
		t.Fatal("recovered summary missing")
	}
	t.Logf("workerd recovery (gateway excluded): %dR/%dW", reads.Load(), writes.Load())
	if reads.Load() <= 0 || reads.Load() > 23 || writes.Load() <= 0 || writes.Load() > 8 {
		t.Fatal("seeded recovery budget drift")
	}
	actions, readErr := snapshot.DataAt("structured.action_items")
	items, ok := actions.([]any)
	if readErr != nil || !ok || len(items) != 1 {
		t.Fatalf("action recovery: %v %v", actions, readErr)
	}
	item, ok := items[0].(map[string]any)
	if !ok || item["description"] != "Ship sample" || item["completed"] != false {
		t.Fatal("wrong recovered action")
	}
	ids, ok := item["source_segment_ids"].([]any)
	if !ok || len(ids) != 1 || ids[0] != "s0" {
		t.Fatal("wrong action citations")
	}
}
