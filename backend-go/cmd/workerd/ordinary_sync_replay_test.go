package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/llmgateway"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncfinalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/integrationfanout"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestOrdinarySyncReplay(t *testing.T) {
	if os.Getenv("OMI_ORDINARY_SYNC_REPLAY") != "1" {
		t.Skip("invoked by the offline ordinary-sync replay driver")
	}
	var input ordinaryReplayInput
	control := json.NewDecoder(os.Stdin)
	if err := control.Decode(&input); err != nil {
		t.Fatal("invalid ordinary-sync replay input")
	}
	emulator := os.Getenv("FIRESTORE_EMULATOR_HOST")
	origin, ok := replayLocalDependencies(input, emulator, os.Getenv("TEST_DATABASE_URL"))
	if !ok {
		t.Fatal("ordinary-sync replay requires synthetic input, an isolated emulator project, and loopback endpoints")
	}
	// The opt-in test runs alone in one process. Disable ambient proxies and
	// Postgres service configuration before any client can resolve a connection.
	t.Setenv("NO_PROXY", "*")
	t.Setenv("no_proxy", "*")
	for _, entry := range os.Environ() {
		key, _, _ := strings.Cut(entry, "=")
		if strings.HasPrefix(key, "PG") || strings.HasSuffix(strings.ToUpper(key), "_PROXY") &&
			!strings.EqualFold(key, "NO_PROXY") {
			t.Setenv(key, "")
		}
	}
	if input.Lifecycle != "" && input.Lifecycle != "fence" && input.Lifecycle != "erase" {
		t.Fatal("unknown replay lifecycle")
	}
	clk := clock.System{}
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: input.Project, Emulator: emulator})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error("could not close replay emulator client")
		}
	})
	policy := queuetest.Policy()
	policy.Workers, policy.MaxAttempts, policy.DeterministicMax = 1, 1, 1
	harness := queuetest.Open(t, policy, workerdKinds()...)
	runtime := finalizationRuntime{docs: docs, family: &finalization.Service{Queue: harness.Store}}
	if bindErr := runtime.bindFinalizationGateway(llmgateway.Config{
		BaseURL: input.Origin, ServiceToken: "replay-only", Timeout: 20 * time.Second,
	}, clk); bindErr != nil {
		t.Fatal(bindErr)
	}
	t.Cleanup(runtime.gateway.Close)
	transport, err := httpx.New(input.Origin, 2, 30*time.Second, clk)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(transport.Close)
	var attemptsMu sync.Mutex
	attempts := map[string][]int{}
	wireFinalizationDocuments(runtime.family, finalizationdocs.Store{
		Docs: docs, Codec: crypt.New(input.Key), Clock: clk, SyncOnly: true,
		IdentityStage:    "local",
		SummaryLedgerTTL: pipelineLedgerTTL(os.LookupEnv),
		ObserveFoldedAttempts: func(phase string, count int) {
			attemptsMu.Lock()
			defer attemptsMu.Unlock()
			attempts[phase] = append(attempts[phase], count)
		},
	}, nil, true)
	// Export independent resolver attempts from the worker, not from the stored document.
	documents, ok := runtime.family.Documents.(finalizationDocuments)
	if !ok {
		t.Fatal("missing serving finalization adapter")
	}
	var resolverMu sync.Mutex
	var resolverExits []map[string]any
	var resolverClock []float64
	documents.store.ObserveSyncResolver = func(exit conversations.SyncResolverExit) {
		resolverMu.Lock()
		defer resolverMu.Unlock()
		resolverExits = append(resolverExits, exit.Summary)
		resolverClock = append(resolverClock, float64(exit.Begin.UnixNano())/1e9, float64(exit.End.UnixNano())/1e9)
	}
	runtime.family.Documents = documents
	wireSyncFinalizationReference(runtime.family, syncfinalization.Reference{
		Client: transport, Bearer: func(context.Context) (string, error) { return "replay-only", nil },
	})
	runtime.family.Integrations = integrationDelivery{service: integrationfanout.Service{
		Sender: replayRecipient(origin, transport), Receipts: integrations.Receipts{Store: docs},
	}}

	var intent finalization.Intent
	if input.HeldAssignment {
		var admitted bool
		intent, admitted = replayHeldAdmission(t, control, runtime, input)
		if !admitted {
			return
		}
	} else {
		intent = replaySyncAdmission(t, runtime.family, input)
	}
	if input.CheckStatus {
		reportReplayStatus(t, runtime.family, intent, "QUEUED")
	}
	handlers := workerdHandlers(runtime.family)
	if handlers[finalization.Kind] != runtime.family {
		t.Fatal("ordinary finalization handler is unavailable")
	}
	if input.Lifecycle == "fence" {
		awaitReplayLifecycle(t, control, "fence")
	}
	harness.Start(handlers)
	job := harness.Settled(intent.JobID)
	if job.Outcome == nil || !slices.Contains(queue.Terminals(), *job.Outcome) {
		t.Fatal("ordinary finalization returned an invalid terminal status")
	}
	if input.CheckStatus {
		reportReplayStatus(t, runtime.family, intent, "TERMINAL")
	}
	if input.HeldAssignment {
		awaitReplayLifecycle(t, control, "settlement")
	}
	if input.Lifecycle == "erase" {
		if *job.Outcome != queue.TerminalSuccess {
			t.Fatal("ordinary finalization did not complete before erasure")
		}
		awaitReplayLifecycle(t, control, "erase")
		replayServingErase(t, input.Owner, docs, harness)
	}
	fmt.Printf("ORDINARY_SYNC_RESULT=%s\nORDINARY_SYNC_CAUSE=%s\n", *job.Outcome, replayCause(job.Reason))
	fmt.Printf("ORDINARY_SYNC_BINDING=%s,%d,%d\n", intent.JobID, intent.Revision, intent.OwnerEpoch)
	attemptsMu.Lock()
	attemptReport, err := json.Marshal(attempts)
	attemptsMu.Unlock()
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("ORDINARY_SYNC_ATTEMPTS=%s\n", attemptReport)
	resolverMu.Lock()
	trace, err := json.Marshal(map[string]any{"exits": resolverExits, "resolver_clock_seconds": resolverClock})
	resolverMu.Unlock()
	if err != nil {
		t.Fatal(err)
	}
	fmt.Printf("ORDINARY_SYNC_SPEAKER_TRACE=%s\n", trace)

}

func replayHeldAdmission(t *testing.T, control *json.Decoder, runtime finalizationRuntime, input ordinaryReplayInput) (finalization.Intent, bool) {
	t.Helper()
	const caller = "sync-replay@example.invalid"
	mux := http.NewServeMux()
	runtime.registerSyncFinalizationControls(mux, config{syncControlAudience: "replay", syncAdmissionCaller: caller},
		func(_ context.Context, bearer, audience string) (*idtoken.Payload, error) {
			if bearer != "replay-only" || audience != "replay" {
				return nil, fmt.Errorf("unexpected replay authorization")
			}
			return &idtoken.Payload{Issuer: "https://accounts.google.com",
				Claims: map[string]any{"email": caller, "email_verified": true}}, nil
		})
	server := httptest.NewServer(mux)
	defer server.Close()
	fmt.Printf("ORDINARY_SYNC_ORIGIN=%s\n", server.URL)
	var binding *syncAdmissionResponse
	if err := control.Decode(&binding); err != nil {
		t.Fatal("missing held admission result")
	}
	if binding == nil {
		return finalization.Intent{}, false
	}
	if binding.JobID == "" || binding.Revision <= 0 || binding.Epoch <= 0 {
		t.Fatal("invalid held admission binding")
	}
	return finalization.Intent{Ref: finalization.Ref{Owner: input.Owner, ID: input.Conversation},
		JobID: binding.JobID, Revision: binding.Revision, OwnerEpoch: binding.Epoch}, true
}

func replaySyncAdmission(t *testing.T, family *finalization.Service, input ordinaryReplayInput) finalization.Intent {
	t.Helper()
	body, err := json.Marshal(syncAdmissionRequest{Owner: input.Owner, Conversation: input.Conversation, PendingEpoch: 1})
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, syncAdmissionPath, bytes.NewReader(body))
	req.Header.Set("Authorization", "Bearer replay-only")
	recorder := httptest.NewRecorder()
	syncAdmissionEndpoint{
		audience: "replay", caller: "sync-replay@example.invalid", family: family,
		validate: func(context.Context, string, string) (*idtoken.Payload, error) {
			return &idtoken.Payload{Issuer: "https://accounts.google.com",
				Claims: map[string]any{"email": "sync-replay@example.invalid", "email_verified": true}}, nil
		},
	}.ServeHTTP(recorder, req)
	var response syncAdmissionResponse
	if recorder.Code != http.StatusOK || json.Unmarshal(recorder.Body.Bytes(), &response) != nil {
		t.Fatalf("serving sync admission returned %d", recorder.Code)
	}
	return finalization.Intent{
		Ref: finalization.Ref{Owner: input.Owner, ID: input.Conversation}, JobID: response.JobID,
		Revision: response.Revision, OwnerEpoch: response.Epoch,
	}
}

type ordinaryReplayInput struct {
	Project        string `json:"Project"`
	Origin         string `json:"Origin"`
	Key            string `json:"Key"`
	Owner          string `json:"Owner"`
	Conversation   string `json:"Conversation"`
	Lifecycle      string `json:"Lifecycle"`
	CheckStatus    bool   `json:"CheckStatus"`
	HeldAssignment bool   `json:"HeldAssignment"`
}

func awaitReplayLifecycle(t *testing.T, control *json.Decoder, event string) {
	t.Helper()
	fmt.Printf("ORDINARY_SYNC_CHECKPOINT=%s\n", event)
	var command string
	if err := control.Decode(&command); err != nil || command != event {
		t.Fatal("missing replay lifecycle acknowledgement")
	}
}

const replayEraseJob = "replay-account-wipe"
const replayEraseClaim = "a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4a3c4"

func replayServingErase(t *testing.T, owner string, docs *docstore.Store, harness *queuetest.Harness) {
	t.Helper()
	endpoint := eraseEndpoint{
		authorize: func(_ context.Context, token string) error {
			if token != "replay-only" {
				return fmt.Errorf("unexpected replay authorization")
			}
			return nil
		},
		markers: docs,
		erase:   harness.Store.EraseQueue,
		report:  func(err error) { t.Error(err) },
	}
	request, err := json.Marshal(eraseRequest{Tenant: owner, JobID: replayEraseJob, Claim: replayEraseClaim})
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, erasePath, bytes.NewReader(request))
	req.Header.Set("Authorization", "Bearer replay-only")
	response := httptest.NewRecorder()
	endpoint.routes().ServeHTTP(response, req)
	var receipt eraseReceipt
	if response.Code != http.StatusOK || json.Unmarshal(response.Body.Bytes(), &receipt) != nil ||
		receipt.JobID != replayEraseJob || receipt.Claim != replayEraseClaim {
		t.Fatalf("serving queue erasure refused: HTTP %d", response.Code)
	}

	conn, err := pgx.Connect(t.Context(), harness.URL)
	if err != nil {
		t.Fatal("could not open replay queue evidence connection")
	}
	defer func() {
		if closeErr := conn.Close(t.Context()); closeErr != nil {
			t.Error("could not close replay queue evidence connection")
		}
	}()
	var jobs, tenants int
	err = conn.QueryRow(t.Context(), `
		SELECT (SELECT count(*) FROM queue_jobs WHERE uid = $1),
		       (SELECT count(*) FROM queue_tenants WHERE uid = $1)`, owner).Scan(&jobs, &tenants)
	if err != nil || jobs != 0 || tenants != 0 {
		t.Fatalf("serving queue erase custody failed: jobs=%d tenants=%d", jobs, tenants)
	}
	fmt.Printf("ORDINARY_SYNC_ERASED=%d,%d\n", jobs, tenants)
}

func replayLocalDependencies(input ordinaryReplayInput, emulator, databaseURL string) (*url.URL, bool) {
	database, dbErr := url.Parse(databaseURL)
	origin, originErr := url.Parse(input.Origin)
	if !strings.HasPrefix(input.Project, "demo-sync-replay-") || len(input.Project) <= len("demo-sync-replay-") ||
		!replayDocumentID(input.Project) || !replayDocumentID(input.Owner) || !replayDocumentID(input.Conversation) ||
		crypt.Check(input.Key) != nil || !loopbackReplayEndpoint(emulator) ||
		dbErr != nil || database.Scheme != "postgres" || !loopbackReplayEndpoint(database.Host) ||
		database.RawQuery != "sslmode=disable" || database.Fragment != "" ||
		originErr != nil || origin.Scheme != "http" || !loopbackReplayEndpoint(origin.Host) ||
		origin.User != nil || origin.Path != "" || origin.RawQuery != "" || origin.ForceQuery || origin.Fragment != "" {
		return nil, false
	}
	return origin, true
}

func replayDocumentID(id string) bool {
	return id != "" && id != "." && id != ".." && len(id) <= 128 && !strings.ContainsAny(id, "/\r\n")
}

func replayCause(reason *queue.Cause) queue.Cause {
	if reason == nil {
		return queue.CauseNone
	}
	for _, kind := range workerdKinds() {
		if slices.Contains(kind.Causes, *reason) {
			return *reason
		}
	}
	switch *reason {
	case queue.CauseAllowanceExhausted, queue.CauseNone, queue.CauseLeaseExpired, queue.CauseHandlerPanic, queue.CauseReconcileExhausted, queue.CauseUnknown:
		return *reason
	default:
		return queue.CauseUnknown
	}
}

func loopbackReplayEndpoint(address string) bool {
	host, port, err := net.SplitHostPort(address)
	number, portErr := strconv.ParseUint(port, 10, 16)
	return err == nil && host == "127.0.0.1" && portErr == nil && number > 0
}

func replayRecipient(origin *url.URL, client *httpx.Client) guardedRecipient {
	return func(ctx context.Context, g queue.Guarded, delivery integrationfanout.Delivery) (integrationfanout.Result, error) {
		if err := g.Err(); err != nil {
			return integrationfanout.Result{}, err
		}
		target, err := url.Parse(delivery.URL)
		if err != nil {
			return integrationfanout.Result{}, finalization.ErrInvalid
		}
		if target.Scheme != origin.Scheme || target.Host != origin.Host ||
			target.User != nil || !strings.HasPrefix(target.Path, "/receive/") {
			return integrationfanout.Result{Disposition: integrationfanout.Rejected}, nil
		}
		fault := client.Do(ctx, httpx.Request{
			Method: http.MethodPost, Path: target.RequestURI(), Body: json.RawMessage(delivery.Body),
			Header: map[string]string{"Idempotency-Key": delivery.IdempotencyKey},
		})
		if fault != nil && fault.Status >= 500 {
			return integrationfanout.Result{Disposition: integrationfanout.Transient}, nil
		}
		if fault != nil {
			return integrationfanout.Result{Disposition: integrationfanout.Rejected}, nil
		}
		return integrationfanout.Result{Disposition: integrationfanout.Accepted}, nil
	}
}

func TestOrdinaryReplayRejectsNonlocalDependencies(t *testing.T) {
	t.Parallel()
	const emulator = "127.0.0.1:8080"
	const database = "postgres://fixture@127.0.0.1:5432/postgres?sslmode=disable"
	input := ordinaryReplayInput{
		Project: "demo-sync-replay-fixture", Origin: "http://127.0.0.1:8001",
		Key: strings.Repeat("x", crypt.MinSecretBytes), Owner: "fixture-owner", Conversation: "fixture-conversation",
	}
	if _, ok := replayLocalDependencies(input, emulator, database); !ok {
		t.Fatal("local fixture refused")
	}
	for _, tc := range []struct {
		name, emulator, database, origin string
	}{
		{"remote emulator", "remote.invalid:8080", database, input.Origin},
		{"remote database", emulator, "postgres://fixture@remote.invalid:5432/postgres?sslmode=disable", input.Origin},
		{"database fallback", emulator, database + "&host=remote.invalid", input.Origin},
		{"remote provider", emulator, database, "http://remote.invalid:8001"},
		{"provider port zero", emulator, database, "http://127.0.0.1:0"},
		{"provider credentials", emulator, database, "http://fixture@127.0.0.1:8001"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			copyInput := input
			copyInput.Origin = tc.origin
			if _, ok := replayLocalDependencies(copyInput, tc.emulator, tc.database); ok {
				t.Fatal("invalid replay dependency accepted")
			}
		})
	}
}

func TestOrdinaryReplaySanitizesCause(t *testing.T) {
	t.Parallel()
	invalid := queue.Cause("synthetic secret\n")
	valid := finalization.CauseChanged
	if replayCause(&invalid) != queue.CauseUnknown || replayCause(&valid) != valid || replayCause(nil) != queue.CauseNone {
		t.Fatal("replay cause must come from the queue or handler registry")
	}
}
