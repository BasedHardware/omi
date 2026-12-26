package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type replayClaim struct {
	lease    sessionstore.Lease
	until    time.Duration
	reported bool
}

type replayCompletion struct {
	lease  sessionstore.Lease
	result session.Result
	due    time.Duration
}

func (r *sessionReplay) pull(ctx context.Context, limit int) ([]sessionstore.Lease, error) {
	return r.store.ClaimGPU(ctx, limit, limit, 7200, replayLease, r.attempts)
}

func (r *sessionReplay) startCompute(ctx context.Context, lease sessionstore.Lease) error {
	input, found := r.chunks[lease.Chunk.Key]
	if !found {
		return errors.New("session claim has no recorded input")
	}
	return r.withLease(ctx, lease, func(a queue.Admitting, token string) error {
		allowed, err := r.store.Authorize(ctx, a, lease.Chunk.Key, token)
		if err != nil || !allowed {
			return err
		}
		pcm, err := r.objects.Open(ctx, a, lease.Chunk.Key, lease.Chunk.Object)
		if err != nil || len(pcm) == 0 {
			return errors.Join(errors.New("recorded PCM unavailable"), err)
		}
		recorded, err := r.SessionResult(input)
		if err != nil {
			return err
		}
		result, err := recordedSessionResult(recorded)
		if err != nil {
			return err
		}
		switch recorded.Fault {
		case "fail_retryable_once":
			return r.retryCompute(ctx, a, lease, false)
		case "lose_response_once":
			// A worker can redeliver the same result against its authorized
			// token after a lost response. No second compute starts.
			r.completions = append(r.completions, replayCompletion{lease, result, r.Elapsed() + replayLease})
			return nil
		case "delay_once":
			r.completions = append(r.completions, replayCompletion{lease, result, r.Elapsed()})
			return nil
		default:
			return r.commitCompute(ctx, a, lease, token, result)
		}
	})
}

func recordedSessionResult(recorded batchstub.SessionResult) (session.Result, error) {
	var payload struct {
		Words []json.RawMessage `json:"words"`
	}
	if err := json.Unmarshal(recorded.Payload, &payload); err != nil {
		return session.Result{}, err
	}
	result := session.Result{Paid: true}
	if recorded.Fault == "fail_retryable_once" || recorded.Speech > 0 && len(payload.Words) == 0 {
		result.Failed = true
	} else if len(payload.Words) > 0 {
		result.Payload, result.SpeechSeconds = recorded.Payload, recorded.Speech
	}
	return result, nil
}

func (r *sessionReplay) withLease(ctx context.Context, lease sessionstore.Lease, fn func(queue.Admitting, string) error) error {
	err := r.base.queue.Tenant(ctx, lease.Chunk.UID, func(scope *queue.Scope) error {
		return fn(scope.Admitting(), lease.Reservation())
	})
	if errors.Is(err, queue.ErrErased) || errors.Is(err, session.ErrLease) {
		// Stale and erased attempts are exercised by the contract scripts.
		return nil
	}
	return err
}

func (r *sessionReplay) commitCompute(ctx context.Context, a queue.Admitting, lease sessionstore.Lease, token string, result session.Result) error {
	settled, err := r.store.SettlementState(ctx, a, lease.Chunk.Key, token, result.Payload != nil)
	if err != nil || settled {
		return err
	}
	changed, err := r.store.Settle(ctx, a, lease.Chunk.Key, token, result)
	if err != nil || !changed {
		return err
	}
	if r.crash == "after_usage_commit" {
		r.crash = ""
		r.completions = append(r.completions, replayCompletion{lease, result, r.Elapsed() + replayLease})
		return nil
	}
	return r.objects.Delete(ctx, a, lease.Chunk.Key, lease.Chunk.Object)
}

func (r *sessionReplay) settleDue(ctx context.Context) error {
	next := r.completions[:0]
	for _, c := range r.completions {
		if c.due > r.Elapsed() {
			next = append(next, c)
			continue
		}
		if err := r.withLease(ctx, c.lease, func(a queue.Admitting, token string) error {
			return r.commitCompute(ctx, a, c.lease, token, c.result)
		}); err != nil {
			return err
		}
	}
	r.completions = next
	return nil
}

func (r *sessionReplay) claimStep(ctx context.Context, who string, hold bool) (bool, error) {
	leases, err := r.pull(ctx, 1)
	if err != nil || len(leases) == 0 {
		return false, err
	}
	lease := leases[0]
	if hold || r.crash == "after_lease" || r.crash == "before_provider_submit" {
		r.claims[who] = replayClaim{lease: lease, until: r.Elapsed() + replayLease}
		r.crash = ""
		return true, nil
	}
	return true, r.startCompute(ctx, lease)
}

func (r *sessionReplay) reportClaim(ctx context.Context, step batchstub.Step) error {
	claim, ok := r.claims[step.Who]
	if !ok {
		return fmt.Errorf("no scripted session claim for %s", step.Do)
	}
	lease := claim.lease
	if step.Do == "complete" {
		if !claim.reported {
			if step.Override != "" {
				return errors.New("cannot override an unreported receipt")
			}
			claim.reported = true
			r.claims[step.Who] = claim
			return r.startCompute(ctx, lease)
		}
		// Replays exercise the persisted reservation. A changed result body
		// still cannot change the settled row or start another compute.
		return r.withLease(ctx, lease, func(a queue.Admitting, token string) error {
			if step.Override == "token" {
				token += "0"
			}
			return r.commitCompute(ctx, a, lease, token, session.Result{})
		})
	}
	return r.withLease(ctx, lease, func(a queue.Admitting, token string) error {
		if step.Do == "heartbeat" {
			until, err := r.store.Heartbeat(ctx, a, lease.Chunk.Key, token, replayLease)
			if err == nil {
				claim.lease.Until, claim.until = until, r.Elapsed()+replayLease
				r.claims[step.Who] = claim
			}
			return err
		}
		return r.retryCompute(ctx, a, lease, false)
	})
}

func (r *sessionReplay) expireClaims(ctx context.Context) error {
	// Clamp only fixture-held reservations as the virtual clock crosses
	// them. Claim/heartbeat/settle still make fences using Postgres time.
	for _, claim := range r.claims {
		if r.Elapsed() < claim.until {
			continue
		}
		lease := claim.lease
		_, err := r.base.pool.Exec(ctx, `/* replay-observe */ UPDATE session_chunks
			SET lease_until=LEAST(lease_until,statement_timestamp())
			WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND authorized_at IS NULL`,
			lease.Chunk.UID, lease.Chunk.Key, lease.Reservation())
		if err != nil {
			return err
		}
	}
	return nil
}

type replayRetry struct {
	uid string
	due time.Duration
}

func (r *sessionReplay) retryCompute(ctx context.Context, a queue.Admitting, lease sessionstore.Lease, terminal bool) error {
	state, err := r.store.FailGPU(ctx, a, lease.Chunk.Key, lease.Reservation(), r.attempts, terminal, nil)
	if err == nil && state == session.Pending {
		r.retries[lease.Chunk.Key] = replayRetry{lease.Chunk.UID, r.Elapsed() + rules.ComputeRetryDelay(lease.Attempt)}
	}
	return err
}

func (r *sessionReplay) advanceRetries(ctx context.Context) error {
	for key, retry := range r.retries {
		if retry.due > r.Elapsed() {
			continue
		}
		if _, err := r.base.pool.Exec(ctx, `/* replay-observe */ UPDATE session_chunks
            SET ready_at=LEAST(ready_at,statement_timestamp())
            WHERE uid=$1 AND chunk_key=$2 AND state='pending'`, retry.uid, key); err != nil {
			return err
		}
		delete(r.retries, key)
	}
	// Shift fixture custody by the virtual elapsed time; this is only an
	// observation hook. Production deadlines are measured on the SQL clock.
	_, err := r.base.pool.Exec(ctx, `/* replay-observe */ UPDATE session_chunks
        SET allowance_deadline=allowance_deadline - ($1::bigint * interval '1 microsecond')
        WHERE state='pending' AND allowance_deadline IS NOT NULL`, (r.Elapsed() - r.lastElapsed).Microseconds())
	return err
}
