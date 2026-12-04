package batchstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ExternalSettler is the transaction-scoped queue outcome seam. Platform owns
// the outcome interpreter, including retry and DoneThen successor semantics.
type ExternalSettler interface {
	SettleExternalTx(context.Context, pgx.Tx, string, string, int64, queue.Outcome) error
}

// External binds queue settlement and the owner-scoped batch attempt ledger.
type External struct {
	*Store
	Settler           ExternalSettler
	MaxAttempts       int
	ExpiryMaxAttempts int
}

type computeAttempt struct {
	Token         int64
	Attempt       int
	LeaseUntil    time.Time
	Settled       bool
	RefusalStreak int
	SpeechSeconds *float64
	VAD           *rules.VADReceipt
}

type computeSnapshot struct {
	input  rules.ComputeInput
	auth   batch.Authority
	policy batch.ComputePolicyRequest
	prior  computeAttempt
	state  rules.UnitState
}

func (e External) externalTx(ctx context.Context, a queue.Admitting, lease batch.ExternalLease, fn func(pgx.Tx, computeSnapshot) error) error {
	if err := a.Err(); err != nil {
		return err
	}
	owner := ownerOf(lease.Key)
	if err := validOwner(a.Tenant(), owner); err != nil || lease.Token <= 0 || lease.Key.SegmentID == "" {
		return ErrScope
	}
	return e.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		snapshot, err := e.readCompute(ctx, tx, lease)
		if err != nil {
			return err
		}
		return fn(tx, snapshot)
	})
}

func (e External) readCompute(ctx context.Context, tx pgx.Tx, lease batch.ExternalLease) (computeSnapshot, error) {
	key := lease.Key
	var s computeSnapshot
	if err := unitWriteFence(ctx, tx, key); err != nil {
		return s, err
	}
	in, auth := &s.input, &s.auth
	var until pgtype.Timestamptz
	var token int64
	var grantToken *int64
	var attempt *computeAttempt
	var envelope *batch.Upload
	var qState, kind string
	var capture float64
	err := tx.QueryRow(ctx, `SELECT u.envelope,u.capture_at_s,u.state,u.result,u.grant_token,u.compute_attempt,
        u.conversation_ids,i.content_id,i.projection_envelope,q.kind,q.state,q.lease_token,q.lease_until,q.attempts,clock_timestamp()
        FROM batch_units u JOIN batch_uploads i USING(uid,engine_epoch,upload_id)
        JOIN queue_jobs q ON q.uid=u.uid AND q.job_key=$4
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$3 AND i.state='admitted' FOR UPDATE OF q`,
		key.OwnerID, key.Epoch, key.SegmentID, lease.JobKey).Scan(&in.Unit, &capture, &s.state, &in.SettledResult,
		&grantToken, &attempt, &auth.ConversationIDs, &auth.ContentID, &envelope, &kind, &qState, &token,
		&until, &in.Attempt, &in.Now)
	if err != nil {
		return s, absent(err)
	}
	in.Unit.Position.CaptureAt = capture
	expected, err := batch.NewJob(batch.Job{Kind: computeKind(in.Unit), OwnerID: key.OwnerID, Epoch: key.Epoch, SegmentID: key.SegmentID})
	if err != nil || expected.Key != lease.JobKey || expected.Kind != kind || in.Unit.Route != rules.Parakeet || envelope == nil {
		return s, queue.ErrLease
	}
	auth.Owner, auth.UploadID, auth.PrivacyGeneration = ownerOf(key), in.Unit.UploadID, in.Unit.PrivacyGeneration
	s.policy = batch.ComputePolicyRequest{ContentID: auth.ContentID, Lane: envelope.Lane, UsagePeriod: envelope.UsagePeriod}
	if qState == string(queue.StateLeased) && s.state == rules.Pending {
		in.CurrentToken, in.LeaseUntil = token, until.Time
	}
	if grantToken != nil {
		in.AdmissionToken = *grantToken
	}
	in.MaxAttempts, in.ExpiryMaxAttempts = max(1, e.MaxAttempts), e.ExpiryMaxAttempts
	if attempt != nil {
		s.prior = *attempt
		in.Attempt, in.PreviousSpeech, in.PreviousVAD, in.RefusalStreak = attempt.Attempt, attempt.SpeechSeconds, attempt.VAD, attempt.RefusalStreak
		if attempt.Settled && (s.state == rules.ResultReady || s.state == rules.Committed) {
			in.SettledToken = attempt.Token
		}
	}
	return s, nil
}

// InspectExternal reads the current lease or the original settled receipt.
func (e External) InspectExternal(ctx context.Context, a queue.Admitting, lease batch.ExternalLease) (rules.ComputeInput, error) {
	var in rules.ComputeInput
	err := e.externalTx(ctx, a, lease, func(_ pgx.Tx, s computeSnapshot) error {
		in = s.input
		return nil
	})
	return in, err
}

// ComputePolicyFacts loads only frozen admitted facts for spend authorization.
func (e External) ComputePolicyFacts(ctx context.Context, a queue.Admitting, lease batch.ExternalLease) (batch.ComputePolicyRequest, batch.Authority, error) {
	var request batch.ComputePolicyRequest
	var authority batch.Authority
	err := e.externalTx(ctx, a, lease, func(tx pgx.Tx, s computeSnapshot) error {
		request, authority = s.policy, s.auth
		return tx.QueryRow(ctx, `SELECT sum((envelope->>'DurationSeconds')::float8) FROM batch_units
            WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3`,
			authority.Owner.ID, authority.Owner.Epoch, authority.UploadID).Scan(&request.TotalAudioSeconds)
	})
	return request, authority, err
}

// ObserveComputeClaim charges each dispatched token once. A replacement claim
// first settles any undisposed predecessor without charging the new token.
func (e External) ObserveComputeClaim(ctx context.Context, a queue.Admitting, lease batch.ExternalLease, queueExpired bool) (batch.ComputeClaim, error) {
	var claim batch.ComputeClaim
	err := e.externalTx(ctx, a, lease, func(tx pgx.Tx, s computeSnapshot) error {
		in := s.input
		if in.CurrentToken != lease.Token || !in.Now.Before(in.LeaseUntil) {
			return queue.ErrLease
		}
		if s.prior.Token == lease.Token && !s.prior.Settled {
			claim.Attempt = s.prior.Attempt
			return nil
		}
		if s.prior.Token > 0 && !s.prior.Settled {
			in.CurrentToken, in.LeaseUntil = s.prior.Token, minTime(s.prior.LeaseUntil, in.Now)
			claim.Expired = &in
			return nil
		}
		if queueExpired {
			return queue.ErrState
		}
		attempt := s.prior
		attempt.Token, attempt.LeaseUntil, attempt.Settled = lease.Token, in.LeaseUntil, false
		attempt.Attempt++
		claim.Attempt = attempt.Attempt
		return saveComputeAttempt(ctx, tx, lease.Key, attempt)
	})
	return claim, err
}

func minTime(a, b time.Time) time.Time {
	if a.Before(b) {
		return a
	}
	return b
}

func saveComputeAttempt(ctx context.Context, tx pgx.Tx, key batch.UnitKey, attempt computeAttempt) error {
	_, err := tx.Exec(ctx, `UPDATE batch_units SET compute_attempt=$4
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3`, key.OwnerID, key.Epoch, key.SegmentID, attempt)
	return err
}

// SettleExternal applies the batch and queue transitions in the same transaction.
func (e External) SettleExternal(ctx context.Context, a queue.Admitting, report batch.Settlement, decision rules.ComputeDecision, outcome queue.Outcome) (batch.SettlementReceipt, error) {
	if e.Settler == nil {
		return batch.SettlementReceipt{}, batch.ErrExternalTransition
	}
	lease := report.Lease
	err := e.externalTx(ctx, a, lease, func(tx pgx.Tx, s computeSnapshot) error {
		in := s.input
		if in.CurrentToken != lease.Token || !in.Now.Before(in.LeaseUntil) || s.prior.Token <= 0 || s.prior.Settled {
			return queue.ErrLease
		}
		if report.Action == rules.ComputeExpire && s.prior.Token >= lease.Token ||
			report.Action != rules.ComputeExpire && s.prior.Token != lease.Token {
			return queue.ErrLease
		}
		if err := applyComputeDecision(ctx, tx, lease.Key, s, decision); err != nil {
			return err
		}
		return e.Settler.SettleExternalTx(ctx, tx, lease.Key.OwnerID, lease.JobKey, lease.Token, outcome)
	})
	if err != nil {
		return batch.SettlementReceipt{}, err
	}
	return batch.SettlementReceipt{Disposition: decision.Disposition, Changed: true}, nil
}

func applyComputeDecision(ctx context.Context, tx pgx.Tx, key batch.UnitKey, s computeSnapshot, decision rules.ComputeDecision) error {
	state := rules.Pending
	switch decision.Disposition {
	case rules.ComputeReady:
		if decision.Result == nil || (s.input.Unit.RequiresAdmission && s.input.AdmissionToken != s.input.CurrentToken) {
			return queue.ErrLease
		}
		state = rules.ResultReady
		if err := insertArtifact(ctx, tx, key, s.auth.PrivacyGeneration, decision.Result.Object, "result"); err != nil {
			return err
		}
	case rules.ComputeWait, rules.ComputeRetry:
	case rules.ComputeQuarantine:
		state = rules.Held
	case rules.ComputeDeadLetter:
		state = rules.Dead
	case rules.ComputeStale, rules.ComputeReplay:
		return queue.ErrState
	default:
		return errors.New("batchstore: invalid compute decision")
	}
	attempt := s.prior
	attempt.Settled, attempt.RefusalStreak = true, decision.RefusalStreak
	if decision.RefundAttempt {
		attempt.Attempt = max(0, attempt.Attempt-1)
	}
	attempt.SpeechSeconds, attempt.VAD = decision.SpeechSeconds, decision.VAD
	_, err := tx.Exec(ctx, `UPDATE batch_units SET state=$4,result=$5,reason=$6,ready_at=CASE WHEN $4='result_ready' THEN clock_timestamp() END,
        grant_token=NULL,compute_grant=NULL,compute_attempt=$7 WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3`,
		key.OwnerID, key.Epoch, key.SegmentID, state, decision.Result, decision.Reason, attempt)
	return err
}

var (
	_ batch.ExternalSnapshot    = External{}
	_ batch.ExternalTransition  = External{}
	_ batch.ComputeIntake       = External{}
	_ batch.ComputeClaimHistory = External{}
)
