package pythonbatch

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	// CausePythonPending means Python is still processing the job.
	CausePythonPending queue.Cause = "python_pending"
	// CausePythonHeld means Python held or parked the job or owner.
	CausePythonHeld queue.Cause = "python_held"
	// CausePythonGone means the job no longer exists.
	CausePythonGone queue.Cause = "python_gone"
	// CausePythonUnreadable means the shadow could not establish the Python state.
	CausePythonUnreadable queue.Cause = "python_unreadable"
)

// Causes lists the adapter causes to register with batchunit.Declaration.
func Causes() []queue.Cause {
	return []queue.Cause{CausePythonPending, CausePythonHeld, CausePythonGone, CausePythonUnreadable}
}

// ResultSpeech observes a Python result by owner and segment. The Transcript carries only a
// digest. Recovery observes the same segment and cannot establish a commit for a Go operation ID.
type ResultSpeech struct{ Source *Source }

var _ batchunit.Speech = ResultSpeech{}

// Prepare binds observation of the Python result digest under the caller's guard.
func (s ResultSpeech) Prepare(_ context.Context, g queue.Guarded, req batchunit.Request) (batchunit.PreparedSpeech, error) {
	if err := checkOwner(g.Err(), g.Tenant(), req.Owner); err != nil {
		return nil, err
	}
	return func(ctx context.Context, active queue.Guarded) (batchunit.Transcript, error) {
		return s.Transcribe(ctx, active, req)
	}, nil
}

// Transcribe observes the result digest or classifies the current Python job state.
func (s ResultSpeech) Transcribe(ctx context.Context, g queue.Guarded, req batchunit.Request) (batchunit.Transcript, error) {
	if err := checkOwner(g.Err(), g.Tenant(), req.Owner); err != nil {
		return batchunit.Transcript{}, err
	}
	return s.result(ctx, req.Owner, req.UnitID)
}

// Recover checks deletion and observes the existing Python job without starting work.
func (s ResultSpeech) Recover(ctx context.Context, g queue.Guarded, req batchunit.Request) (batchunit.Transcript, error) {
	if err := checkOwner(g.Err(), g.Tenant(), req.Owner); err != nil {
		return batchunit.Transcript{}, err
	}
	// batchunit.Service.Exhausted calls Recover without Accounts.Runnable.
	if err := s.Source.accountFence(ctx, req.Owner); err != nil {
		return batchunit.Transcript{}, err
	}
	return s.result(ctx, req.Owner, req.UnitID)
}

func (s ResultSpeech) result(ctx context.Context, owner, segment string) (batchunit.Transcript, error) {
	snaps, err := s.Source.lookupSegments(ctx, owner, "jobs", []string{segment})
	if err != nil {
		return batchunit.Transcript{}, classifyRead(err)
	}
	snap := snaps[0]
	if !snap.Exists {
		return batchunit.Transcript{}, queue.Classify(batchunit.ErrNotCommitted, queue.Fail(CausePythonGone))
	}
	switch disposition(field[string](snap.Fields, "state")) {
	case speechReady:
		if digest := resultDigest(snap.Fields); digest != "" {
			return batchunit.Transcript{Text: "py:" + digest}, nil
		}
	case speechPending:
		delay := s.pendingDelay(optionalNumber(snap.Fields["enqueued_at"]))
		return batchunit.Transcript{}, queue.Classify(batchunit.ErrNotCommitted, queue.Yield(CausePythonPending, delay))
	case speechHeld:
		return batchunit.Transcript{}, queue.Classify(batchunit.ErrNotCommitted, queue.Fail(CausePythonHeld))
	case speechUnreadable:
	}
	return batchunit.Transcript{}, classifyRead(errUnreadable)
}

type speechDisposition uint8

const (
	speechUnreadable speechDisposition = iota
	speechReady
	speechPending
	speechHeld
)

func disposition(state string) speechDisposition {
	switch state {
	// backend/utils/batch_pipeline/scheduler.py:1027 and backend/utils/batch_pipeline/merge.py:980.
	case "result_ready", "committed":
		return speechReady
	// backend/utils/batch_pipeline/scheduler.py:295,357,460; backend/utils/batch_pipeline/
	// provider_stt_admission.py:41; backend/utils/batch_pipeline/provider_stt.py:107.
	// Record reservations wait for admission or recovery (backend/database/
	// batch_pipeline_record_lease_recovery.py:90 and backend/database/record_recovery_gate.py:10).
	case "ready", "leased", "retry", "provider_pending", "provider_running", "record_pending", "record_recovery_waiting":
		return speechPending
	// backend/utils/batch_pipeline/retry_policy.py:35-40; backend/database/batch_pipeline_quarantine_recovery.py:815;
	// backend/database/batch_pipeline_allowance_hold.py:8; backend/utils/batch_pipeline/vendor_route_contracts.py:508;
	// backend/utils/batch_pipeline/provider_stt.py:108-109; backend/database/batch_pipeline_recovery.py:35-40.
	case "quarantined", "dead", "allowance_held", "vendor_held", "provider_superseded", "privacy_blocked":
		return speechHeld
	default:
		return speechUnreadable
	}
}

// pendingDelay uses the persisted enqueue clock (backend/utils/batch_pipeline/scheduler.py:459)
// to advance backoff across restarts and refunded Go yields.
func (s ResultSpeech) pendingDelay(enqueued *float64) time.Duration {
	delay := time.Minute
	if enqueued == nil || s.Source.Clock == nil {
		return delay
	}
	now := s.Source.Clock.Now()
	age := float64(now.Unix()) + float64(now.Nanosecond())/1e9 - *enqueued
	for age >= delay.Seconds() && delay < 10*time.Minute {
		age -= delay.Seconds()
		delay = min(2*delay, 10*time.Minute)
	}
	return delay
}

func classifyRead(err error) error {
	rejected := errors.Is(err, errUnreadable) || errors.Is(err, docstore.ErrPath) || errors.Is(err, docstore.ErrOwnerMismatch)
	if call, ok := errors.AsType[*docstore.CallError](err); ok {
		rejected = call.Kind == docstore.KindRejected
	}
	if rejected {
		return queue.Classify(err, queue.Fail(CausePythonUnreadable))
	}
	return queue.Classify(err, queue.Retry(CausePythonUnreadable, 0))
}
