package rules

import (
	"errors"
	"strings"
	"time"
	"unicode/utf8"
)

// BatchRetryBackoff and BatchRetryBackoffCap are the base and cap for PA-1.
// Doubling from attempt one reaches the cap on attempt eight, the last
// exponent Python evaluates (scheduler.py:47,355–364).
const (
	BatchRetryBackoff    = 5 * time.Second
	BatchRetryBackoffCap = 600 * time.Second
)

// ComputeRetryDelay returns the delay after an already charged attempt.
// Python clamps both ends of the exponent (scheduler.py:355–364).
func ComputeRetryDelay(attempt int) time.Duration {
	return min(BatchRetryBackoffCap, BatchRetryBackoff<<uint(min(max(1, attempt), 8)-1))
}

// ComputeRetryDue tests the inclusive due boundary (scheduler.py:374–381,1232–1235).
// The caller selects a retry row and applies policy parking before making it ready.
func ComputeRetryDue(now, dueAt time.Time) bool {
	return !dueAt.IsZero() && !now.Before(dueAt)
}

// DecideCompute applies B11–B13 to the row observed under the queue lock.
// CurrentToken is nonzero only for a leased row. A settled result is supplied
// only for result_ready or committed. ExpiryMaxAttempts <= 0 means the expiry
// cap is off or observe-only. inputURIHash is the SHA-256 hex digest of the
// authoritative staged URI, computed by the shell. A malformed report returns
// an error before the shell can apply any decision.
func DecideCompute(in ComputeInput, inputURIHash string) (ComputeDecision, error) {
	if in.Action == ComputeComplete {
		return completeCompute(in, inputURIHash)
	}
	if in.Action == ComputeFail && !ValidFailureEvidence(in.Evidence) {
		return ComputeDecision{}, errors.New("invalid compute failure evidence")
	}
	if !matchesComputeLease(in) {
		return ComputeDecision{Disposition: ComputeStale}, nil
	}
	switch in.Action {
	case ComputeComplete:
		// Completion checks settled replay before the live lease above.
		return ComputeDecision{Disposition: ComputeStale}, nil
	case ComputeFail:
		return failCompute(in, inputURIHash)
	case ComputeDefer:
		return deferCompute(in), nil
	case ComputeRelease:
		// Go applies ExpiryMaxAttempts only on expiry. The Python pump also
		// applies its retry cap when releasing a charged attempt.
		return retryCompute(in, "lease_released"), nil
	case ComputeExpire:
		// retry_policy.py:64–82 and utils/capture/retry_cap.py:29–36.
		if in.ExpiryMaxAttempts > 0 && in.Attempt >= in.ExpiryMaxAttempts {
			return quarantineCompute(in), nil
		}
		return retryCompute(in, "lease_expired"), nil
	default:
		return ComputeDecision{}, errors.New("invalid compute action")
	}
}

func matchesComputeLease(in ComputeInput) bool {
	if in.Token <= 0 || in.Token != in.CurrentToken || in.LeaseUntil.IsZero() {
		return false
	}
	if in.Action == ComputeExpire {
		return !in.Now.Before(in.LeaseUntil)
	}
	return in.Now.Before(in.LeaseUntil)
}

// completeCompute ports contracts.py:347–390 and scheduler.py:1017–1038.
func completeCompute(in ComputeInput, inputURIHash string) (ComputeDecision, error) {
	if err := ValidateComputeResult(in.Unit, in.Result, inputURIHash); err != nil {
		return ComputeDecision{}, err
	}
	stale := ComputeDecision{Disposition: ComputeStale}
	if in.SettledResult != nil {
		if in.Token <= 0 || in.Token != in.SettledToken || !sameComputeResult(in.Result, in.SettledResult) {
			return stale, nil
		}
		return ComputeDecision{Disposition: ComputeReplay, Result: in.SettledResult}, nil
	}
	if !matchesComputeLease(in) || (in.Unit.RequiresAdmission && in.AdmissionToken != in.Token) {
		return stale, nil
	}
	return ComputeDecision{Disposition: ComputeReady, Result: in.Result}, nil
}

// ValidateComputeResult validates the B11 receipt before its operation identity
// is compared with the server's expected operation. Binding to the operation,
// reading artifacts and validating their contents belong to the caller.
// contracts.py:347–367 and batch-go-wire.md, Compute actions.
func ValidateComputeResult(unit Unit, result *ResultReceipt, inputURIHash string) error {
	if unit.Key.SegmentID == "" || utf8.RuneCountInString(unit.Key.SegmentID) > 128 ||
		strings.Contains(unit.Key.SegmentID, "/") {
		return errors.New("invalid compute segment identity")
	}
	if result == nil || result.Operation == "" || result.Object.Generation <= 0 ||
		result.Object.URI == "" || len(result.Object.URI) > 2048 {
		return errors.New("invalid compute result reference")
	}
	switch result.Outcome {
	case Success, Silence, NoRecoverableSpeech:
	default:
		return errors.New("invalid compute result outcome")
	}
	if !validVADObservation(unit, result.SpeechSeconds, result.VAD, inputURIHash) ||
		!validWorkerImageDigest(result.WorkerImageDigest) {
		return errors.New("invalid compute result evidence")
	}
	if _, ok := decodeLanguageReceipt(result.LanguageReceipt); !ok {
		return errors.New("invalid compute language receipt")
	}
	return nil
}

// sameComputeResult accepts a missing optional rolling-deploy field on either
// side. The immutable object, operation and outcome are always compared.
// contracts.py:380–390 and batch-go-wire.md, Compute actions.
func sameComputeResult(a, b *ResultReceipt) bool {
	if a.Operation != b.Operation || a.Object != b.Object || a.Outcome != b.Outcome ||
		(a.SpeechSeconds != nil && b.SpeechSeconds != nil && *a.SpeechSeconds != *b.SpeechSeconds) ||
		(a.VAD != nil && b.VAD != nil && *a.VAD != *b.VAD) ||
		(a.WorkerImageDigest != "" && b.WorkerImageDigest != "" && a.WorkerImageDigest != b.WorkerImageDigest) {
		return false
	}
	if absentLanguageReceipt(a.LanguageReceipt) || absentLanguageReceipt(b.LanguageReceipt) {
		return true
	}
	expected, _ := decodeLanguageReceipt(a.LanguageReceipt)
	stored, valid := decodeLanguageReceipt(b.LanguageReceipt)
	return valid && expected == stored
}

func retryCompute(in ComputeInput, reason string) ComputeDecision {
	return ComputeDecision{
		Disposition: ComputeRetry, Reason: reason, DueAt: in.Now.Add(ComputeRetryDelay(in.Attempt)),
		RefusalStreak: in.RefusalStreak, SpeechSeconds: in.PreviousSpeech, VAD: in.PreviousVAD,
	}
}

// quarantineCompute leaves retained inputs untouched. The shell clears the
// lease, removes merge eligibility and stamps the configured held deadline.
// retry_policy.py:15–61.
func quarantineCompute(in ComputeInput) ComputeDecision {
	return ComputeDecision{
		Disposition: ComputeQuarantine, Reason: "worker_failed", RefusalStreak: in.RefusalStreak,
		SpeechSeconds: in.PreviousSpeech, VAD: in.PreviousVAD,
	}
}

// failCompute uses the scheduler cap, independently of the expiry mode.
// scheduler.py:1047–1088 and contracts.py:332–343.
func failCompute(in ComputeInput, inputURIHash string) (ComputeDecision, error) {
	ev := in.Evidence
	if !validMeasuredSpeech(in.PreviousSpeech, in.Unit.DurationSeconds) ||
		!validVADObservation(in.Unit, ev.SpeechSeconds, ev.VAD, inputURIHash) {
		return ComputeDecision{}, errors.New("invalid compute VAD evidence")
	}
	in.PreviousSpeech = maxMeasuredSpeech(in.PreviousSpeech, ev.SpeechSeconds)
	if ev.VAD != nil {
		in.PreviousVAD = ev.VAD
	}
	if ev.Quarantine || ev.WorkerFailure != nil || in.Attempt >= in.MaxAttempts {
		return quarantineCompute(in), nil
	}
	return retryCompute(in, "worker_failed"), nil
}

// deferCompute refunds the attempt and keeps wait separate from worker failure.
// The shell supplies Python's 30 s default for an omitted retry_after.
// scheduler.py:67–73,1123–1174.
func deferCompute(in ComputeInput) ComputeDecision {
	streak, delay := in.RefusalStreak, in.RetryAfter
	if in.AdmissionRefused {
		if streak < 0 || streak > 5 {
			streak = 0
		}
		streak = min(streak+1, 5)
		delay = max(delay, min(300*time.Second, 30*time.Second<<uint(streak-1)))
	}
	delay = max(time.Second, min(24*time.Hour, delay))
	return ComputeDecision{
		Disposition: ComputeWait, Reason: in.HeldReason, DueAt: in.Now.Add(delay), RefundAttempt: true,
		RefusalStreak: streak, SpeechSeconds: in.PreviousSpeech, VAD: in.PreviousVAD,
	}
}
