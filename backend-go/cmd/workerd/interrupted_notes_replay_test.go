package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"os"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/llmgateway"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncfinalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// Invoked by the gateway's cross-runtime emulator test, with a pending source
// and a loopback gateway. Drop the acknowledgment only after durable settlement.
func TestInterruptedNotesHandbackReplay(t *testing.T) {
	raw := os.Getenv("OMI_F6_HANDOFF_FIXTURE")
	if raw == "" {
		t.Skip("invoked by the Python F6 gateway emulator fixture")
	}
	var input ordinaryReplayInput
	if err := json.Unmarshal([]byte(raw), &input); err != nil {
		t.Fatal("invalid handback fixture")
	}
	endpoint := os.Getenv("FIRESTORE_EMULATOR_HOST")
	origin, ok := replayLocalDependencies(input, endpoint, os.Getenv("TEST_DATABASE_URL"))
	if !ok {
		t.Fatal("handback fixture requires isolated loopback dependencies")
	}
	proxy := httputil.NewSingleHostReverseProxy(origin)
	var posts, plans atomic.Int32
	proxy.ModifyResponse = func(response *http.Response) error {
		if response.Request.Method == http.MethodPost && response.StatusCode == http.StatusOK {
			response.Header.Del("X-Omi-Idempotency-Key")
		}
		return nil
	}
	gateway := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodPost {
			posts.Add(1)
		}
		proxy.ServeHTTP(w, r)
	}))
	t.Cleanup(gateway.Close)
	reference := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		// Change context on retry while keeping the source revision the same.
		prompt := plans.Add(1)
		if _, writeErr := fmt.Fprintf(w, `{"messages":[{"role":"system","text":"Fixture notes"},{"role":"user","text":"Go prompt %d"}]}`, prompt); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	t.Cleanup(reference.Close)

	clk := clock.System{}
	documents, err := docstore.Open(t.Context(), docstore.Config{Project: input.Project, Emulator: endpoint})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := documents.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	policy := queuetest.Policy()
	policy.Workers, policy.MaxAttempts, policy.DeterministicMax = 1, 2, 2
	h := queuetest.Open(t, policy, workerdKinds()...)
	runtime := finalizationRuntime{docs: documents, family: &finalization.Service{Queue: h.Store, Integrations: syntheticEffects{}}}
	if bindErr := runtime.bindFinalizationGateway(llmgateway.Config{
		BaseURL: gateway.URL, ServiceToken: "test-gateway-service-token", Timeout: 10 * time.Second,
	}, clk); bindErr != nil {
		t.Fatal(bindErr)
	}
	t.Cleanup(runtime.gateway.Close)
	transport, err := httpx.New(reference.URL, 1, 5*time.Second, clk)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(transport.Close)
	wireFinalizationDocuments(runtime.family, finalizationdocs.Store{Docs: documents, Clock: clk, SyncOnly: true}, nil, false)
	wireSyncFinalizationReference(runtime.family, syncfinalization.Reference{
		Client: transport, Bearer: func(context.Context) (string, error) { return "fixture", nil },
	})

	validate := func(_ context.Context, token, audience string) (*idtoken.Payload, error) {
		if token != "fixture" || audience != "fixture" {
			return nil, fmt.Errorf("unexpected identity")
		}
		return &idtoken.Payload{Issuer: "https://accounts.google.com", Claims: map[string]any{
			"email": "fixture@example.invalid", "email_verified": true,
		}}, nil
	}
	post := func(mux *http.ServeMux, path string, data any) *httptest.ResponseRecorder {
		t.Helper()
		body, err := json.Marshal(data)
		if err != nil {
			t.Fatal(err)
		}
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, path, bytes.NewReader(body))
		r.Header.Set("Authorization", "Bearer fixture")
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		return w
	}
	admission := http.NewServeMux()
	runtime.registerSyncFinalizationControls(admission, config{syncControlAudience: "fixture", syncAdmissionCaller: "fixture@example.invalid"}, validate)
	admitted := post(admission, syncAdmissionPath, syncAdmissionRequest{
		Owner: input.Owner, Conversation: input.Conversation, PendingEpoch: 1, SourceRevision: 1,
	})
	var bound syncAdmissionResponse
	if admitted.Code != http.StatusOK || json.Unmarshal(admitted.Body.Bytes(), &bound) != nil {
		t.Fatalf("fresh serving admission returned %d", admitted.Code)
	}
	h.Start(workerdHandlers(runtime.family))
	job := h.Settled(bound.JobID)
	if job.State != queue.StateParked || job.Outcome == nil || *job.Outcome != queue.TerminalFailure || job.Step != finalization.StepNotes {
		t.Fatalf("lost acknowledgment did not park the notes operation: %+v", job)
	}
	if job.Reason == nil || *job.Reason != finalization.CauseChanged || plans.Load() != 2 || posts.Load() != 1 {
		t.Fatalf("prompt drift must retain the paid receipt: reason %v, plans %d, posts %d", job.Reason, plans.Load(), posts.Load())
	}
	operator := http.NewServeMux()
	runtime.registerSyncFinalizationControls(operator, config{syncControlAudience: "fixture", syncOperator: "fixture@example.invalid"}, validate)
	result := post(operator, syncHandbackPath, map[string]any{
		"owner": input.Owner, "conversation": input.Conversation, "revision": bound.Revision, "epoch": bound.Epoch, "queue_epoch": job.Token,
	})
	if result.Code != http.StatusNoContent {
		t.Fatalf("interrupted handback returned %d", result.Code)
	}
}
