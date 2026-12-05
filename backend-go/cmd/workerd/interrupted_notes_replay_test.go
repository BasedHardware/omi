package main

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/llmgateway"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type interruptedNotesPrompt struct{}

func (interruptedNotesPrompt) PrepareNotes(_ context.Context, g queue.Guarded, _ finalization.Claim, _ finalization.Conversation) (finalization.NotesPlan, error) {
	return finalization.NotesPlan{Messages: []finalization.Message{
		{Role: "system", Text: "Return synthetic notes as JSON."},
		{Role: "user", Text: "The fixture original notes input."},
	}}, g.Err()
}

type interruptedAfterGateway struct{ finalization.Gateway }

func (g interruptedAfterGateway) Complete(ctx context.Context, guard queue.Guarded, request finalization.CompletionRequest) (string, error) {
	if _, err := g.Gateway.Complete(ctx, guard, request); err != nil {
		return "", err
	}
	return "", queue.Classify(errors.New("fixture interruption before notes persistence"), queue.Fail(finalization.CauseInvalid))
}

// TestInterruptedNotesWithLiveGateway is launched by the Python Firestore
// integration suite, which serves the real gateway and counts provider attempts.
func TestInterruptedNotesWithLiveGateway(t *testing.T) {
	origin := os.Getenv("OMI_HANDOFF_TEST_GATEWAY")
	if origin == "" {
		t.Skip("launched by the Python interrupted handback emulator test")
	}
	base, err := url.Parse(origin)
	if err != nil || base.Scheme != "http" || !loopbackIP(base.Hostname()) {
		t.Fatal("gateway fixture must be on loopback")
	}
	host, _, err := net.SplitHostPort(os.Getenv("FIRESTORE_EMULATOR_HOST"))
	if err != nil || !loopbackIP(host) {
		t.Fatal("Firestore emulator must be on loopback")
	}
	dbURL, err := url.Parse(os.Getenv("TEST_DATABASE_URL"))
	if err != nil || !loopbackIP(dbURL.Hostname()) {
		t.Fatal("Postgres fixture must be on loopback")
	}
	project := os.Getenv("OMI_HANDOFF_TEST_PROJECT")
	owner := os.Getenv("OMI_HANDOFF_TEST_OWNER")
	if project == "" || owner == "" {
		t.Fatal("missing fixture identity")
	}

	clk := clock.System{}
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: os.Getenv("FIRESTORE_EMULATOR_HOST")})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := store.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	policy := queuetest.Policy()
	policy.Workers, policy.MaxAttempts, policy.DeterministicMax = 1, 1, 1
	h := queuetest.Open(t, policy, workerdKinds()...)
	effects := syntheticEffects{}
	family := &finalization.Service{
		Queue: h.Store, Meeting: effects, Batch: effects, Effects: effects, Targets: effects, Integrations: effects,
		NotesPrompt: interruptedNotesPrompt{},
	}
	wireFinalizationDocuments(family, finalizationdocs.Store{Docs: store, Clock: clk, SyncOnly: true}, nil, true)
	runtime := finalizationRuntime{family: family}
	if bindErr := runtime.bindFinalizationGateway(llmgateway.Config{
		BaseURL: origin, ServiceToken: "test-gateway-service-token", Timeout: 10 * time.Second, AdmitNotesV2: true,
	}, clk); bindErr != nil {
		t.Fatal(bindErr)
	}
	t.Cleanup(runtime.gateway.Close)
	family.Gateway = interruptedAfterGateway{family.Gateway}
	ref := finalization.Ref{Owner: owner, ID: "interrupted"}
	intent, err := family.Admit(t.Context(), finalization.AdmissionRequest{
		Ref: ref, Trigger: rules.SyncUpdate, RequiresDispatch: true, DispatchAvailable: true, PendingOwnerEpoch: 1,
	})
	if err != nil || intent.JobID == "" {
		t.Fatalf("Go admission: %v", err)
	}
	h.Start(workerdHandlers(family))
	parked := h.Settled(intent.JobID)
	if parked.State != queue.StateParked || parked.Step != finalization.StepNotes ||
		parked.Reason == nil || *parked.Reason != finalization.CauseInvalid {
		t.Fatalf("Go did not stop at the injected pre-persist boundary: %v", parked)
	}
	handoff := syncAdmissionEndpoint{
		family: family, audience: "fixture", caller: "fixture@example.invalid",
		validate: func(context.Context, string, string) (*idtoken.Payload, error) {
			return &idtoken.Payload{Issuer: "https://accounts.google.com",
				Claims: map[string]any{"email": "fixture@example.invalid", "email_verified": true}}, nil
		},
	}
	body := fmt.Sprintf(`{"owner":%q,"conversation":%q,"revision":%d,"epoch":%d,"queue_epoch":%d}`,
		ref.Owner, ref.ID, intent.Revision, intent.OwnerEpoch, parked.Token)
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, syncHandbackPath, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer fixture-token")
	resp := httptest.NewRecorder()
	handoff.recoverCustody(resp, req)
	if resp.Code != http.StatusNoContent {
		t.Fatalf("Go handback through the real gateway GET: status %d", resp.Code)
	}
	// A repeated operator request is idempotent, and the old queue owner
	// cannot re-open the job once the Python epoch has committed.
	if err := family.HandbackInterruptedSync(t.Context(), ref, intent.Revision, intent.OwnerEpoch, parked.Token); err != nil {
		t.Fatalf("repeat handback: %v", err)
	}
	if err := family.RedriveFoldedSync(t.Context(), ref, intent.Revision, intent.OwnerEpoch, parked.Token); !errors.Is(err, queue.ErrState) {
		t.Fatalf("former Go owner redrive = %v", err)
	}
}

func loopbackIP(host string) bool {
	address := net.ParseIP(host)
	return address != nil && address.IsLoopback()
}
