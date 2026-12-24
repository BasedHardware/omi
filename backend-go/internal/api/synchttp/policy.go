package synchttp

import (
	"context"
	"errors"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Admission describes external policy facts before a job can acquire custody.
// A zero result admits the batch using the configured default clock policy.
type Admission struct {
	Standby, BackfillPaused, DailyCap, Restricted, Locked bool
	RetrySeconds, WaitSeconds                             int
	CheckpointOwner                                       string
}

// RefusedError is a policy refusal that an intake found while it held its custody
// barriers, before it staged any byte. The edge answers it as a Preflight
// refusal; it never changes the batch.
type RefusedError struct{ Admission Admission }

func (*RefusedError) Error() string { return "upload refused by policy" }

// Refuses reports whether this admission refuses the batch.
func (a Admission) Refuses(b Batch) bool { return policyResult(a, &b).Status != 0 }

// PortError identifies an expected failure of the worker or storage boundary.
type PortError string

// Port failures have closed meanings and never expose upstream error strings.
const (
	ErrIncumbent      PortError = "incumbent upload"
	ErrCapturePending PortError = "capture deletion pending"
	ErrPrivacyBlocked PortError = "privacy blocked"
	ErrDecodeFailed   PortError = "audio decode failed"
	ErrUnavailable    PortError = "batch unavailable"
	ErrWrongOwner     PortError = "wrong job owner"
	ErrTransportDown  PortError = "receipt transport unavailable"
	ErrDeleting       PortError = "account pending deletion"
	ErrLegacyDeclined PortError = "no batch route"
)

func (f PortError) Error() string { return string(f) }

func workerError(err error) output {
	switch {
	case errors.Is(err, ErrCapturePending):
		return retryAfter(coded(503, "sync_capture_deletion_pending", "Keep local audio while recording ownership is checked"), 60)
	case errors.Is(err, ErrPrivacyBlocked):
		return coded(409, "sync_batch_privacy_blocked", "Capture is unavailable for server processing")
	case errors.Is(err, ErrWrongOwner):
		return detail(403, "Not authorized to view this sync job")
	case errors.Is(err, ErrDecodeFailed):
		return coded(400, "audio_decode_failed", "Audio decode failed")
	case errors.Is(err, ErrUnavailable):
		return retryAfter(coded(503, "sync_batch_unavailable", "Sync is temporarily unavailable; retain local audio"), 30)
	case errors.Is(err, ErrLegacyDeclined):
		return retryAfter(reply(409, fields{"code": "sync_content_retry_later", "reason": "dependency_warming",
			"detail": "Sync is moving to a new pipeline; local audio was not consumed", "poll_after_ms": 60000}), 60)
	default:
		return uploadError()
	}
}

func retryAfter(o output, n int) output {
	o.Header = headers{"Retry-After": strconv.Itoa(n)}
	return o
}

func policyResult(a Admission, b *Batch) output {
	b.Locked = a.Locked
	if a.Standby {
		return retryAfter(coded(503, "sync_ledger_fence_cutover", "Sync is briefly pausing safely; local audio was not consumed"), 60)
	}
	if a.WaitSeconds > 0 && b.Repair == "" {
		return pending(a.WaitSeconds)
	}
	if b.Lane == "fresh" {
		if a.Restricted {
			n := a.RetrySeconds
			if n == 0 {
				n = 3600
			}
			o := retryAfter(coded(429, "fair_use_restricted", "Account temporarily restricted due to fair-use policy"), min(max(n, 1), 30*86400))
			o.Header["X-Omi-Rate-Limit-Reason"] = "fair_use"
			return o
		}
		if a.CheckpointOwner != "" {
			if b.Conversation != "" && b.Conversation != a.CheckpointOwner {
				return reply(409, fields{"code": "end_checkpoint_owner_mismatch"})
			}
			b.Conversation = a.CheckpointOwner
		}
	} else if a.BackfillPaused || a.DailyCap && b.Repair == "" {
		msg := "Historical recovery is paused; local audio was not consumed"
		n := 3600
		if !a.BackfillPaused {
			msg = "Daily historical recovery limit reached; local audio was not consumed"
			n = int(b.Received.UTC().Truncate(24 * time.Hour).Add(24 * time.Hour).Sub(b.Received).Seconds())
		}
		o := retryAfter(coded(503, "backfill_capacity", msg), max(1, n))
		o.Header["X-Omi-Rate-Limit-Reason"] = "backfill_capacity"
		return o
	}
	return output{}
}

func (p Ports) receipts(ctx context.Context, c apix.Call, results []Status, fallback []string) output {
	if len(results)+len(fallback) > 0 {
		check, cancel := context.WithTimeout(ctx, 3*time.Second)
		defer cancel()
		if err := p.Store.Check(check, c); err != nil {
			if errors.Is(err, ErrDeleting) {
				return reply(503, fields{"status": "account_pending_deletion"})
			}
			return detail(503, "Receipt waiter unavailable")
		}
	}
	return reply(200, fields{"receipts": results, "fallback": fallback})
}
