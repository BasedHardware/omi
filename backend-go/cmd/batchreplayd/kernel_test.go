package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchledger"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const (
	replayOwners = "batch_pipeline_local_owners"
	replayLedger = "sync_content_ledger_local"
)

// kernelQueueFixture implements the transaction seams until Platform ships
// them. It only accepts the unordered no-funding-hold fixtures in this case.
// All claims, worker execution and post-compute continuations use the real queue.
type kernelQueueFixture struct {
	commit queue.NewJob
}

func (kernelQueueFixture) EnqueueBatchTx(ctx context.Context, tx pgx.Tx, owner string, jobs []queue.NewJob) error {
	for _, job := range jobs {
		if job.Tenant != owner || job.OrderKey != nil || job.Initializing && job.Kind != batch.AdmissionRecoveryKind {
			return queue.ErrState
		}
		if _, err := tx.Exec(ctx, `INSERT INTO queue_jobs
          (job_key,uid,kind,format,subject,meta,order_at,order_sub_us,order_sort,state,step,ready_at,run_at,initializing)
          VALUES ($1,$2,$3,$4,$5,$6,to_timestamp(0),0,'','ready',$7,clock_timestamp(),clock_timestamp(),$8)
          ON CONFLICT DO NOTHING`, job.Key, owner, job.Kind, job.Format, job.Subject, job.Meta, job.Step, job.Initializing); err != nil {
			return err
		}
	}
	return nil
}

func (f kernelQueueFixture) SettleExternalTx(ctx context.Context, tx pgx.Tx, owner, key string, token int64, _ queue.Outcome) error {
	tag, err := tx.Exec(ctx, `UPDATE queue_jobs SET state='completed',outcome='success',ready_at=NULL,lease_until=NULL,
        intent=NULL,intent_transient=false,step=$4
        WHERE uid=$1 AND job_key=$2 AND lease_token=$3 AND state='leased' AND lease_until>clock_timestamp()`,
		owner, key, token, batch.StepSettled)
	if err != nil {
		return err
	}
	if tag.RowsAffected() != 1 {
		return queue.ErrLease
	}
	return f.EnqueueBatchTx(ctx, tx, owner, []queue.NewJob{f.commit})
}

type recordedPolicy struct{}

func (recordedPolicy) Funding(context.Context, queue.Admitting, batch.Authority) (rules.AdmissionInput, error) {
	return rules.AdmissionInput{}, nil
}

func (recordedPolicy) Authorize(context.Context, queue.Admitting, batch.ComputePolicyRequest) (batch.ComputeGrant, error) {
	return batch.ComputeGrant{Allowed: true}, nil
}

func (recordedPolicy) AuthorizeProvider(context.Context, queue.Guarded, batch.PaidRequest) (batch.ComputeGrant, error) {
	return batch.ComputeGrant{}, queue.ErrState
}

type recordedAuthority struct {
	*batchledger.Ledger
	ref batch.ObjectRef
}

func (a recordedAuthority) CheckExternalResult(ctx context.Context, scope queue.Admitting, auth batch.Authority, r batch.ResultReceipt) error {
	if r.Object != a.ref || r.Outcome != rules.Silence {
		return queue.ErrAbsent
	}
	return a.CheckExternal(ctx, scope, auth)
}

func readReplayFixture(t *testing.T, name string) []byte {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("../../../backend/testing/batch_replay", name))
	replayOK(t, err)
	return data
}

func replayOK(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func seedReplayLedger(t *testing.T, docs docstoretest.Bench, upload batch.Upload) {
	t.Helper()
	key := sha256.Sum256([]byte(upload.OwnerID))
	id := hex.EncodeToString(key[:])
	for path, row := range map[string]map[string]any{
		"users/" + upload.OwnerID:             {"data_protection_level": "standard"},
		replayOwners + "/" + id:               {"batch_engine": "go", "batch_engine_epoch": upload.Epoch},
		"batch_pipeline_privacy/" + id:        {"generation": upload.PrivacyGeneration, "blocked": false, "purging": false, "memo_blocked": false, "memo_schema": 1, "memo_token": strings.Repeat("1", 32)},
		"batch_pipeline_privacy_global/epoch": {"value": "recorded-global-epoch", "seq": 1, "frozen": false},
	} {
		_, err := docs.Raw.Doc(path).Set(t.Context(), row)
		replayOK(t, err)
	}
}

func TestRecordedStrictSilenceThroughKernelAndFirestore(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	clk := clock.System{}
	u, result, err := batchstub.KernelSilence(
		readReplayFixture(t, "corpus/S/s12-strict-zero-vad.json"), readReplayFixture(t, "fixtures/silence-v1.json"),
		clk.Now().Add(time.Hour))
	replayOK(t, err)
	h := queuetest.Open(t, queuetest.Policy(), append(batch.Declarations(), batch.AdmissionRecoveryDeclaration(), batch.FollowupDeclaration())...)
	pool, err := pgxpool.New(ctx, h.URL)
	replayOK(t, err)
	t.Cleanup(pool.Close)
	docs := docstoretest.Open(t)
	seedReplayLedger(t, docs, u)
	ledger, err := batchledger.New(docs.Store, clk, nil, batchledger.Config{
		OwnerCollection: replayOwners, ContentCollection: replayLedger, AdmissionPolicy: recordedPolicy{},
	})
	replayOK(t, err)
	key := batch.UnitKey{OwnerID: u.OwnerID, Epoch: u.Epoch, SegmentID: u.Units[0].Key.SegmentID}
	gpu, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID})
	replayOK(t, err)
	result.Operation = queue.OperationID(gpu.Key, batch.StepCompute)
	commit, err := batch.NewJob(batch.Job{Kind: batch.KindCommit, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID,
		UploadID: u.UploadID, CommitReceipt: &result})
	replayOK(t, err)
	fixture := kernelQueueFixture{commit: commit}
	store := batchstore.New(pool, fixture)
	replayOK(t, store.Migrate(ctx))
	replayOK(t, h.Store.Tenant(ctx, u.OwnerID, func(scope *queue.Scope) error {
		return store.SeedOwner(ctx, scope.Admitting(), batch.Owner{ID: u.OwnerID, Epoch: u.Epoch}, rules.Head{})
	}))
	admission := batch.Admission{Queue: h.Store, Intake: store, Prepare: store, Facts: store, Clock: store, Ledger: ledger}
	admitted, err := admission.Admit(ctx, u)
	replayOK(t, err)
	if admitted.Disposition != rules.Accepted {
		t.Fatalf("admission = %s", admitted.Disposition)
	}

	external := batchstore.External{Store: store, Settler: fixture, MaxAttempts: 3}
	compute := batch.Compute{Queue: h.Store, Leases: batch.QueueExternal{Queue: h.Store, ExternalSnapshot: external, Transitions: external},
		Units: store, History: external, Intake: external, Policy: recordedPolicy{}, Ledger: recordedAuthority{ledger, result.Object}}
	runRecordedCompute(t, compute, result)

	conversations := batchconv.Store{Docs: docs.Store, Clock: clk, OwnerCollection: replayOwners, LedgerCollection: replayLedger}
	follow := batchfollow.Runtime{Coordination: store, Store: batchfollow.Store{
		Docs: docs.Store, Clock: clk, OwnersCollection: replayOwners, LedgerCollection: replayLedger,
	}}
	project, followup := follow.Wire(batch.ProjectWorker{Inputs: batchstore.ProjectionInputs{Store: store},
		Writes: conversations, Completion: batch.CompletionWorker{Ledger: ledger, Retention: store}})
	h.Start(map[string]queue.Handler{
		string(batch.KindCommit):  batch.CommitHandler{Store: store, Clock: clk},
		string(batch.KindProject): project,
		batch.FollowupKind:        followup,
	})
	projectJob, err := batch.NewJob(batch.Job{Kind: batch.KindProject, OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID, LogSequence: 1})
	replayOK(t, err)
	for _, id := range []string{commit.Key, projectJob.Key, "bjc:" + queue.OperationID(projectJob.Key, string(batch.ProjectComplete))} {
		job := h.Settled(id)
		if *job.Outcome != queue.TerminalSuccess {
			t.Fatalf("%s outcome = %v, worker errors = %v", job.Kind, *job.Outcome, h.Reports())
		}
	}
	var committed, projected int
	replayOK(t, pool.QueryRow(ctx, "SELECT log_sequence,projected_sequence FROM batch_owners WHERE uid=$1 AND engine_epoch=$2",
		u.OwnerID, u.Epoch).Scan(&committed, &projected))
	if committed != 1 || projected != 1 {
		t.Fatalf("committed=%d projected=%d", committed, projected)
	}
	assertSilenceLedger(t, docs, u, key)
}

func runRecordedCompute(t *testing.T, compute batch.Compute, result batch.ResultReceipt) {
	t.Helper()
	ctx := t.Context()
	claims, err := compute.ClaimGPU(ctx, batch.PullRequest{Limit: 1, MaxItemSeconds: 7200})
	replayOK(t, err)
	if len(claims) != 1 {
		t.Fatal("missing external claim")
	}
	delivered, err := compute.Delivered(ctx, claims[0])
	replayOK(t, err)
	grant, err := compute.Authorize(ctx, delivered.Lease)
	replayOK(t, err)
	if !grant.Allowed {
		t.Fatal("recorded spend policy refused compute")
	}
	invalid := result
	invalid.Outcome = "unknown"
	report := batch.Settlement{Lease: delivered.Lease, Action: rules.ComputeComplete, Result: &invalid}
	_, err = compute.Settle(ctx, report)
	var invalidReport *batch.InvalidComputeReport
	if !errors.As(err, &invalidReport) {
		t.Fatalf("invalid report was not classified: %v", err)
	}
	report.Result = &result
	first, err := compute.Settle(ctx, report)
	replayOK(t, err)
	replay, err := compute.Settle(ctx, report)
	replayOK(t, err)
	if !first.Changed || first.Disposition != rules.ComputeReady || replay.Changed || replay.Disposition != rules.ComputeReplay {
		t.Fatalf("complete and replay: %+v, %+v", first, replay)
	}
}

func assertSilenceLedger(t *testing.T, docs docstoretest.Bench, u batch.Upload, key batch.UnitKey) {
	t.Helper()
	ledger, err := docs.Raw.Doc("users/" + u.OwnerID + "/" + replayLedger + "/" + u.ContentID).Get(t.Context())
	replayOK(t, err)
	goRow := ledger.Data()["batch_go"].(map[string]any)
	parts := goRow["parts"].(map[string]any)
	part := parts[key.SegmentID+":"+key.SegmentID].(map[string]any)
	view := goRow["status"].(map[string]any)
	result := view["result"].(map[string]any)
	if part["disposition"] != string(batch.PartEmpty) || view["status"] != "completed" ||
		result["total_segments"] != int64(1) || view["failed_segments"] != int64(0) {
		t.Fatalf("unexpected Firestore projection or completion: %v, %v", part["disposition"], view)
	}
}
