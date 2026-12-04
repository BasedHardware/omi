package batch

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// PublishProjectionStatus materializes durable polling facts without running
// upload completion. An adapter can call it for admission, compute and hold
// transitions that do not append a projection entry (intake.py:285-499).
func PublishProjectionStatus(ctx context.Context, g queue.Guarded, ledger ProjectionStatusLedger, auth Authority, version int64, input rules.PhonePollInput) error {
	return writePhoneStatus(ctx, g, ledger, auth, version, derivePhoneStatus(input))
}

func derivePhoneStatus(in rules.PhonePollInput) PhoneStatus {
	poll := rules.DerivePhonePoll(in)
	status := PhoneStatus{Poll: poll}
	if poll.RetryAfter != nil {
		status.RetryAt = time.Unix(in.Now.Unix()+*poll.RetryAfter, 0).UTC()
	}
	return status
}

func writePhoneStatus(ctx context.Context, g queue.Guarded, ledger ProjectionStatusLedger, auth Authority, version int64, status PhoneStatus) error {
	switch status.Poll.Access {
	case rules.PollNotFound, rules.PollForbidden:
		return nil
	case rules.PollAllowed, rules.PollPrivacyBlocked:
	}
	if version <= 0 || auth.Owner.ID != g.Tenant() || status.Poll.JobID != "" && status.Poll.JobID != auth.UploadID {
		return ErrProjectionInvariant
	}
	return ledger.PublishPhoneStatus(ctx, g, PhoneStatusWrite{Authority: auth, Version: version, Status: status})
}

// LedgerFields encodes the already-derived view as the Python poll reads it.
// Privacy denials expose no result fields. RetryAt is Unix seconds.
func (s PhoneStatus) LedgerFields() map[string]any {
	p := s.Poll
	if p.Access == rules.PollPrivacyBlocked {
		return map[string]any{"privacy_blocked": true}
	}
	fields := map[string]any{
		"status": p.Status, "lane": p.Lane, "total_files": p.TotalFiles,
		"total_segments": p.TotalSegments, "processed_segments": p.ProcessedSegments,
		"successful_segments": p.SuccessfulSegments, "failed_segments": p.FailedSegments,
		"errors": p.Errors, "poll_after_ms": p.PollAfterMS, "result": statusResult(p.Result),
	}
	if p.Reason != "" {
		fields["reason_code"] = p.Reason
	}
	if p.IncludeCompletedAt {
		fields["completed_at"] = p.CompletedAt
	}
	if !s.RetryAt.IsZero() {
		fields["retry_at"] = s.RetryAt.Unix()
	}
	return fields
}

func statusResult(r *rules.ContentResult) map[string]any {
	if r == nil {
		return nil
	}
	fields := map[string]any{
		"new_memories": r.NewMemories, "updated_memories": r.UpdatedMemories,
		"total_segments": r.TotalSegments, "failed_segments": r.FailedSegments, "errors": r.Errors,
	}
	if r.HeldAudio {
		fields["held_audio"] = true
	}
	if r.FrameOutcomes != nil {
		ranges := make([]map[string]any, 0, len(r.FrameOutcomes))
		for _, f := range r.FrameOutcomes {
			ranges = append(ranges, map[string]any{
				"capture_root": f.CaptureRoot, "clock_epoch": f.ClockEpoch,
				"start": f.Start, "end": f.End, "status": f.Status,
			})
		}
		fields["frame_outcomes_v1"] = ranges
	}
	return fields
}
