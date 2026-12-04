package main

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchledger"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const replayLease = 120 * time.Second

type kernel struct {
	lost     map[string]lostCompute
	retryDue map[string]time.Duration
	delayed  *batch.ComputeLease

	batchstub.KernelCorpus
	queue             *queue.Store
	store             *batchstore.Store
	pool              *pgxpool.Pool
	docs              *docstore.Store
	observer          *docstore.Store
	ledger            *batchledger.Ledger
	admission         batch.Admission
	results           map[string]batchstub.RecordedResult
	edits             map[string][]batchcompare.Edit
	assignmentError   error
	assignmentFailure error
	wallStart         time.Time
	uploads           map[string]batch.Upload
	seeded            map[string]bool
	last              map[string]int64
	completed         map[string]string
	erased            map[string]bool
	paused            map[string]bool
	claims            map[string]batch.ComputeLease
	scriptLeases      map[string]scriptedLease
	unsupported       []string
	fairUse           map[string]int64
	fairMu            sync.Mutex
	committed         int
}

func openKernel(ctx context.Context, url, emulator, seedEndpoint string) (*kernel, error) {
	if !validLocal(emulator) || !validLocal(seedEndpoint) {
		return nil, errors.New("kernel replay requires loopback Firestore")
	}
	policy := queue.Config{Lease: replayLease, Backoff: 10 * time.Millisecond, BudgetDelay: time.Minute,
		GateTimeout: time.Hour, GateAbandoned: "gate_abandoned", MaxAttempts: 3, DeterministicMax: 2, ReconcileMax: 3, Workers: 1}
	kinds := append(batch.Declarations(), batch.AdmissionRecoveryDeclaration(), batch.FollowupDeclaration())
	q, err := queue.Open(ctx, url, policy, kinds, nil, clock.System{})
	if err != nil {
		return nil, err
	}
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		q.Close()
		return nil, err
	}
	k := &kernel{queue: q, pool: pool, store: batchstore.New(pool, q), wallStart: time.Now()}
	k.results, k.uploads = map[string]batchstub.RecordedResult{}, map[string]batch.Upload{}
	k.seeded, k.erased, k.paused = map[string]bool{}, map[string]bool{}, map[string]bool{}
	k.last, k.completed, k.fairUse = map[string]int64{}, map[string]string{}, map[string]int64{}
	k.claims = map[string]batch.ComputeLease{}
	k.scriptLeases = map[string]scriptedLease{}
	k.lost = map[string]lostCompute{}
	k.retryDue = map[string]time.Duration{}
	k.edits = map[string][]batchcompare.Edit{}
	if err := k.openStores(ctx, emulator, seedEndpoint); err != nil {
		return nil, errors.Join(err, k.close())
	}
	return k, nil
}

func (k *kernel) openStores(ctx context.Context, emulator, seedEndpoint string) error {
	if err := k.queue.Migrate(ctx); err != nil {
		return err
	}
	if err := k.store.Migrate(ctx); err != nil {
		return err
	}
	project := "demo-batch-" + strings.ToLower(rand.Text())
	var err error
	k.docs, err = docstore.Open(ctx, docstore.Config{Project: project, Emulator: emulator})
	if err != nil {
		return err
	}
	k.observer, err = docstore.Open(ctx, docstore.Config{Project: project, Emulator: seedEndpoint})
	if err != nil {
		return err
	}
	k.ledger, err = batchledger.New(k.docs, clock.System{}, nil, batchledger.Config{OwnerCollection: replayOwners,
		ContentCollection: replayLedger, AdmissionPolicy: k, CompletionBilling: batchledger.HourlyBilling{}, FairUse: k})
	k.admission = batch.Admission{Queue: k.queue, Intake: k.store, Prepare: k.store, Facts: k.store, Clock: k.store, Ledger: k.ledger}
	return err
}

func (k *kernel) close() error {
	var err error
	if k.docs != nil {
		err = k.docs.Close()
	}
	if k.observer != nil {
		err = errors.Join(err, k.observer.Close())
	}
	k.pool.Close()
	k.queue.Close()
	return err
}

func (k *kernel) Funding(_ context.Context, a queue.Admitting, auth batch.Authority) (rules.AdmissionInput, error) {
	return k.KernelCorpus.Funding(auth.Owner.ID), a.Err()
}

func (*kernel) Authorize(context.Context, queue.Admitting, batch.ComputePolicyRequest) (batch.ComputeGrant, error) {
	return batch.ComputeGrant{Allowed: true}, nil
}

func (*kernel) AuthorizeProvider(context.Context, queue.Guarded, batch.PaidRequest) (batch.ComputeGrant, error) {
	return batch.ComputeGrant{}, queue.ErrState
}

func (k *kernel) ReadResult(_ context.Context, g queue.Guarded, snapshot batch.ProjectionSnapshot) ([]byte, error) {
	result, ok := k.results[snapshot.Unit.Key.SegmentID]
	if !ok || snapshot.Authority.Owner.ID != g.Tenant() || result.Receipt.Object != snapshot.Input.Entry.Result.Object {
		return nil, queue.ErrAbsent
	}
	return slices.Clone(result.Payload), g.Err()
}

func (k *kernel) RecordSpeech(_ context.Context, owner, source, onceKey string, milliseconds int64) error {
	k.fairMu.Lock()
	defer k.fairMu.Unlock()
	key := owner + "\x00" + source + "\x00" + onceKey
	if previous, ok := k.fairUse[key]; ok && previous != milliseconds {
		return batchledger.ErrConflict
	}
	k.fairUse[key] = milliseconds
	return nil
}

func (k *kernel) Step(ctx context.Context, step batchstub.Step, index int) error {
	if err := k.Advance(step); err != nil {
		return err
	}
	switch step.Do {
	case "advance":
		return k.advanceCompute(ctx)
	case "upload":
		return k.admit(ctx, step.Upload)
	case "drain":
		return k.drain(ctx)
	case "pump":
		if k.paused[step.Who] {
			return k.pauseClaim(ctx, step.Who)
		}
		return k.drain(ctx)
	case "pause":
		k.paused[step.Who] = true
		return nil
	case "resume":
		delete(k.paused, step.Who)
		if claim, ok := k.claims[step.Who]; ok {
			delete(k.claims, step.Who)
			if !k.erased[claim.Unit.Key.OwnerID] {
				k.unsupported = append(k.unsupported, "resume_live_claim")
			}
		}
		return nil
	case "privacy":
		return k.purge(ctx, step.Owner)
	case "entitlement":
		return k.observeEntitlement(ctx, step)
	case "checkpoint":
		return k.checkpoint(ctx, index)
	case "lease":
		return k.scriptedLease(ctx, step.Who)
	case "heartbeat":
		return k.scriptedHeartbeat(ctx, step.Who)
	case "complete":
		return k.scriptedComplete(ctx, step)
	case "poll":
		return k.scriptedPoll(ctx, step, index)
	default:
		return fmt.Errorf("unsupported replay step: %s", step.Do)
	}
}

func (k *kernel) workers(ctx context.Context) (*queue.Workers, error) {
	conv := batchconv.Store{Docs: k.docs, Clock: clock.System{}, OwnerCollection: replayOwners, LedgerCollection: replayLedger}
	follow := batchfollow.Runtime{Coordination: k.store, Store: batchfollow.Store{
		Docs: k.docs, Clock: clock.System{}, OwnersCollection: replayOwners, LedgerCollection: replayLedger, Index: replayIndex{},
	}}
	project, followup := follow.Wire(batch.ProjectWorker{Inputs: batchstore.ProjectionInputs{Store: k.store,
		Results: batchconv.Results{Bytes: k, Policy: replayProjectionPolicy(), MaxVADSeconds: 300}},
		Writes: conv, AtomicAssign: k.recordAssignment(conv), Assign: batchconv.PlanAssignment,
		Completion: batch.CompletionWorker{Ledger: k.ledger, Retention: k.store, Usage: k.ledger}})
	return queue.Start(ctx, k.queue, map[string]queue.Handler{
		string(batch.KindCommit):  batch.CommitHandler{Store: k.store, Clock: clock.System{}},
		string(batch.KindProject): project, batch.FollowupKind: followup,
	}, func(error) {})
}

// replayIndex acknowledges idempotent, derived index work locally. It avoids
// cloud index side effects while leaving the Firestore readiness path intact.
type replayIndex struct{}

func (replayIndex) InvalidatePeople(_ context.Context, g queue.Guarded, owner, _ string) error {
	if owner != g.Tenant() {
		return queue.ErrState
	}
	return g.Err()
}

func (replayIndex) ConvergeSearch(_ context.Context, g queue.Guarded, owner, _, _ string) error {
	if owner != g.Tenant() {
		return queue.ErrState
	}
	return g.Err()
}

// Match the reference simulator's default-on assignment policies.
func replayProjectionPolicy() batch.ProjectionPolicy {
	return batch.ProjectionPolicy{AuthoritativeSpeakerLabels: true, Fields: map[string]json.RawMessage{
		"processing_hold": json.RawMessage("true"),
		"recorded_time":   json.RawMessage("true"),
	}}
}
