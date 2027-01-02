package main

import (
	"context"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncfinalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/integrationfanout"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type guardedRecipient func(context.Context, queue.Guarded, integrationfanout.Delivery) (integrationfanout.Result, error)

func (f guardedRecipient) Send(ctx context.Context, g queue.Guarded, d integrationfanout.Delivery) (integrationfanout.Result, error) {
	return f(ctx, g, d)
}

func TestF14DeliveryUsesActiveFinalizationGuardAndReceipt(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	const owner = "delivery-owner"
	calls := 0
	sender := guardedRecipient(func(_ context.Context, g queue.Guarded, d integrationfanout.Delivery) (integrationfanout.Result, error) {
		calls++
		if g.Tenant() != owner || g.Err() != nil || d.IdempotencyKey != "conversation:fixture:finalization:1" {
			t.Error("delivery lost its original guard or key")
		}
		return integrationfanout.Result{Disposition: integrationfanout.Transient}, nil
	})
	port := integrationDelivery{service: integrationfanout.Service{Sender: sender, Receipts: integrations.Receipts{Store: bench.Store}}}
	guard := queuetest.Guarded(t, owner, "fixture")
	event := finalization.IntegrationEvent{ConversationID: "fixture", Revision: 1, FanoutKey: "conversation:fixture:finalization:1"}
	targets := []finalization.Target{{AppID: "app", Enabled: true, Created: true, URL: "https://synthetic.invalid"}}
	if dropped, err := port.Deliver(t.Context(), guard, event, targets, finalization.DeliveryBudget{Attempt: 1, Epoch: 1}); dropped || err == nil {
		t.Fatalf("transient delivery spent its receipt: %v %v", dropped, err)
	}
	for range 2 {
		if dropped, err := port.Deliver(t.Context(), guard, event, targets, finalization.DeliveryBudget{Attempt: 2, Epoch: 1, Final: true}); !dropped || err != nil {
			t.Fatalf("final disposition: %v %v", dropped, err)
		}
	}
	if calls != 2 {
		t.Fatalf("expected retry and one final drop, got %d calls", calls)
	}
}

func TestDeliveryBooksAttemptsEvenOnRetry(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	guard := queuetest.Guarded(t, "owner", "job")
	sender := guardedRecipient(func(_ context.Context, _ queue.Guarded, d integrationfanout.Delivery) (integrationfanout.Result, error) {
		if d.AppID == "retry" {
			return integrationfanout.Result{Disposition: integrationfanout.Transient, Status: 503, Failure: integrationfanout.HTTPFailure}, nil
		}
		return integrationfanout.Result{Disposition: integrationfanout.Accepted, Status: 200, Message: "hello"}, nil
	})
	port := integrationDelivery{service: integrationfanout.Service{Sender: sender, Receipts: integrations.Receipts{Store: bench.Store}}}
	targets := []finalization.Target{{AppID: "market", Enabled: true, Created: true, URL: "https://synthetic.invalid"}, {AppID: "retry", Enabled: true, Created: true, URL: "https://synthetic.invalid"}}
	for _, epoch := range []int64{7, 7, 8} {
		if _, err := port.Deliver(t.Context(), guard, finalization.IntegrationEvent{ConversationID: "cid", Revision: 1}, targets, finalization.DeliveryBudget{Attempt: 1, Epoch: epoch}); err == nil {
			t.Fatal("missing retry")
		}
	}
	owner := bench.Raw.Collection("users").Doc("owner")
	health, err := owner.Collection("integration_attempts").Documents(t.Context()).GetAll()
	if err != nil || len(health) != 3 {
		t.Fatalf("want three distinct health attempts, got %d, %v", len(health), err)
	}
	effects, err := owner.Collection("integration_terminal_effects").Documents(t.Context()).GetAll()
	if err != nil || len(effects) != 1 || effects[0].Data()["record_usage"] != true || effects[0].Data()["message"] != "hello" {
		t.Fatalf("missing unique usage and message: %v %v", effects, err)
	}
	data := effects[0].Data()
	for key, want := range map[string]any{"conversation_id": "cid", "revision": int64(1), "app_id": "market", "claim_token": int64(7), "number": int64(1), "status": int64(200), "failure": int64(0), "disposition": int64(integrationfanout.Accepted)} {
		if data[key] != want {
			t.Errorf("%s = %v, want %v", key, data[key], want)
		}
	}
}

func TestDeliveryRecoversSettledEffectsAfterRestart(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	guard := queuetest.Guarded(t, "owner", "job")
	calls := 0
	sender := guardedRecipient(func(context.Context, queue.Guarded, integrationfanout.Delivery) (integrationfanout.Result, error) {
		calls++
		return integrationfanout.Result{Disposition: integrationfanout.Rejected, Status: 400, Failure: integrationfanout.HTTPFailure}, nil
	})
	service := func() integrationfanout.Service {
		return integrationfanout.Service{Sender: sender, Receipts: integrations.Receipts{Store: bench.Store}}
	}
	event := integrationfanout.Event{ConversationID: "cid", Revision: 1, FanoutKey: "conversation:cid:finalization:1"}
	target := integrationfanout.Target{Enabled: true, Created: true, URL: "https://synthetic.invalid"}
	// Simulate a crash before the worker can consume the successful receipt write.
	if _, err := service().DeliverGuarded(t.Context(), guard, event, []integrationfanout.Target{target}, integrationfanout.Budget{Number: 1, ClaimToken: 7}); err != nil {
		t.Fatal(err)
	}
	for _, epoch := range []int64{8, 9} {
		dropped, err := (integrationDelivery{service: service()}).Deliver(t.Context(), guard, finalization.IntegrationEvent(event), []finalization.Target{finalization.Target(target)}, finalization.DeliveryBudget{Attempt: 2, Epoch: epoch})
		if !dropped || err != nil || calls != 1 {
			t.Fatalf("dropped=%v err=%v sends=%d", dropped, err, calls)
		}
	}
	owner := bench.Raw.Collection("users").Doc("owner")
	effects, err := owner.Collection("integration_terminal_effects").Documents(t.Context()).GetAll()
	if err != nil || len(effects) != 1 || effects[0].Data()["claim_token"] != int64(7) || effects[0].Data()["dead_letter"] != true || effects[0].Data()["idempotency_key"] != event.FanoutKey {
		t.Fatalf("missing recovered DLQ descriptor: %v %v", effects, err)
	}
	attempts, err := owner.Collection("integration_attempts").Documents(t.Context()).GetAll()
	if err != nil || len(attempts) != 1 || attempts[0].Data()["claim_token"] != int64(7) || attempts[0].Data()["status"] != int64(400) {
		t.Fatalf("lost original attempt: %v %v", attempts, err)
	}
}

func TestRecoverUsageWithoutEligibleTargets(t *testing.T) {
	t.Parallel()
	for _, state := range []string{"disabled", "cleared", "locked", "discarded", "historical", "removed"} {
		t.Run(state, func(t *testing.T) {
			t.Parallel()
			bench := docstoretest.Open(t)
			guard := queuetest.Guarded(t, "owner", "job")
			store := integrations.Receipts{Store: bench.Store}
			port := integrationDelivery{service: integrationfanout.Service{Receipts: store}}
			event := finalization.IntegrationEvent{
				ConversationID: "cid",
				Revision:       1,
				Locked:         state == "locked",
				Discarded:      state == "discarded",
				Historical:     state == "historical",
			}
			targets := []finalization.Target{{AppID: "market", Enabled: state != "disabled", Created: true, URL: "https://example.invalid"}}
			if state == "cleared" {
				targets[0].URL = ""
			}
			if state == "removed" {
				targets = nil
			}
			for _, rev := range []int64{1, 2} {
				id := integrationfanout.Receipt{ConversationID: "cid", Revision: rev, AppID: "market"}
				a := integrationfanout.Attempt{Receipt: id, Disposition: integrationfanout.Accepted, RecordUsage: true, ClaimToken: 7}
				if err := store.Record(t.Context(), guard, a); err != nil {
					t.Fatal(err)
				}
			}
			for range 2 {
				if _, err := port.Deliver(t.Context(), guard, event, targets, finalization.DeliveryBudget{Epoch: 8}); err != nil {
					t.Fatal(err)
				}
			}
			effects, err := bench.Raw.Collection("users").Doc("owner").Collection("integration_terminal_effects").Documents(t.Context()).GetAll()
			if err != nil || len(effects) != 1 || effects[0].Data()["record_usage"] != true || effects[0].Data()["claim_token"] != int64(7) || effects[0].Data()["revision"] != int64(1) {
				t.Fatalf("recovered effects=%v err=%v", effects, err)
			}
		})
	}
}

type interruptedDelivery struct{ *finalization.Service }

func (h interruptedDelivery) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	if run.Job().Attempts == 1 {
		// The receipt was persisted but the worker stopped before bookkeeping.
		return queue.Retry(finalization.CauseStore, 0)
	}
	return h.Service.Work(ctx, run)
}

func TestServingSyncReplayBooksReceiptBeforeStaleFence(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	h := queuetest.OpenCopy(t, queueSchema, queuetest.Policy(), workerdKinds()...)
	store := integrations.Receipts{Store: bench.Store}
	service := &finalization.Service{Queue: h.Store, NotesPrompt: syncfinalization.Reference{},
		Integrations: integrationDelivery{service: integrationfanout.Service{Receipts: store}}}
	wireFinalizationDocuments(service, finalizationdocs.Store{Docs: bench.Store, Clock: clock.System{}, SyncOnly: true}, nil, true)
	ref := finalization.Ref{Owner: "owner", ID: "cid"}
	jobID := finalization.JobID(ref, 1)
	guard := queuetest.Guarded(t, ref.Owner, jobID)
	id := integrationfanout.Receipt{ConversationID: ref.ID, Revision: 1, AppID: "market"}
	if err := store.Record(t.Context(), guard, integrationfanout.Attempt{Receipt: id, Disposition: integrationfanout.Accepted, RecordUsage: true, ClaimToken: 7}); err != nil {
		t.Fatal(err)
	}
	// Ownership has moved back to Python by the time BeginSync runs.
	if _, err := bench.Raw.Doc("conversation_finalization_jobs/"+jobID).Set(t.Context(), map[string]any{
		"status": "queued", "schema_version": int64(1), "finalization_engine": "python",
		"uid": ref.Owner, "conversation_id": ref.ID, "finalization_revision": int64(1), "processing_trigger": "sync_update",
	}); err != nil {
		t.Fatal(err)
	}
	if _, err := service.Dispatch(t.Context(), finalization.Intent{Ref: ref, JobID: jobID, Revision: 1, Trigger: rules.SyncUpdate}); err != nil {
		t.Fatal(err)
	}
	h.Start(map[string]queue.Handler{finalization.Kind: interruptedDelivery{service}})
	job := h.Settled(jobID)
	if job.Outcome == nil || *job.Outcome != queue.TerminalFenced || job.Attempts != 2 {
		t.Fatalf("expected stale replay: %+v", job)
	}
	effects, err := bench.Raw.Collection("users").Doc(ref.Owner).Collection("integration_terminal_effects").Documents(t.Context()).GetAll()
	if err != nil || len(effects) != 1 || effects[0].Data()["record_usage"] != true || effects[0].Data()["claim_token"] != int64(7) {
		t.Fatalf("recovered effects=%v err=%v", effects, err)
	}
}

type deleteOnResolve struct{ bench docstoretest.Bench }

func (d deleteOnResolve) Resolve(ctx context.Context, g queue.Guarded, claim finalization.Claim, _ finalization.Conversation) ([]finalization.Target, error) {
	// Resolve runs after ClaimFanout and before the first delivery.
	_, err := d.bench.Raw.Doc("users/"+g.Tenant()+"/deleted_conversations/"+claim.Intent.Ref.ID).Set(ctx, map[string]any{})
	target := finalization.Target{Enabled: true, Created: true, URL: "http://127.0.0.1", Body: []byte("{}")}
	app := target
	app.AppID = "market"
	return []finalization.Target{target, app}, err
}

func TestWorkerClosesDeletedFanoutWithoutBookkeeping(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	ref := finalization.Ref{Owner: "owner", ID: "conversation"}
	if _, err := bench.Raw.Doc("users/owner/conversations/conversation").Set(t.Context(), map[string]any{
		"status": "in_progress", "sync_content_revision": int64(1), "transcript_segments": []map[string]any{{"text": "synthetic speech"}},
	}); err != nil {
		t.Fatal(err)
	}
	policy := queuetest.Policy()
	policy.Workers = 2
	h := queuetest.OpenCopy(t, queueSchema, policy, workerdKinds()...)
	effects := syntheticEffects{}
	s := &finalization.Service{Queue: h.Store, Meeting: effects, Effects: effects, Targets: deleteOnResolve{bench}, Batch: effects,
		Gateway: &syntheticGateway{beforeFirstCompletion: func(context.Context) error { return nil }}}
	store := finalizationdocs.Store{Docs: bench.Store, Clock: clock.System{}}
	wireFinalizationDocuments(s, store, nil, true)
	registry := prometheus.NewRegistry()
	runtime := finalizationRuntime{family: s, docs: bench.Store}
	if err := runtime.bindIntegrationDelivery(store.Clock, registry); err != nil {
		t.Fatal(err)
	}
	defer runtime.sender.Close()
	intent, err := s.Admit(t.Context(), finalization.AdmissionRequest{Ref: ref, Trigger: rules.CaptureEnd})
	if err != nil || intent.JobID == "" {
		t.Fatalf("admit: %v", err)
	}
	h.Start(workerdHandlers(s))
	job := h.Settled(intent.JobID)
	if job.State != queue.StateCompleted || job.Outcome == nil || *job.Outcome != queue.TerminalFenced || job.Attempts != 1 {
		t.Fatalf("expected terminal stale job, got %+v", job)
	}
	row, err := bench.Raw.Doc("conversation_finalization_jobs/" + intent.JobID).Get(t.Context())
	if err != nil || row.Data()["fanout_status"] != "fenced" || row.Data()["status"] != "completed" {
		t.Fatalf("fanout closure: %v, %v", row, err)
	}
	for collection, want := range map[string]int{"integration_attempts": 0, "integration_terminal_effects": 0, "integration_delivery_receipts": 2} {
		docs, readErr := bench.Raw.Doc("users/owner").Collection(collection).Documents(t.Context()).GetAll()
		if readErr != nil || len(docs) != want {
			t.Fatalf("%s: %d, %v", collection, len(docs), readErr)
		}
	}
	metrics, err := registry.Gather()
	if err != nil || len(metrics) != 1 || metrics[0].GetName() != "omi_go_conversation_webhook_suppressed_total" ||
		len(metrics[0].Metric) != 1 || len(metrics[0].Metric[0].Label) != 0 || metrics[0].Metric[0].GetCounter().GetValue() != 2 {
		t.Fatalf("suppression metric: %v, %v", metrics, err)
	}
}
