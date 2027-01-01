package pythonbatch

import (
	"crypto/sha256"
	"encoding/hex"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The immutable envelope comes from backend/utils/batch_pipeline/scheduler.py:452-469
// and backend/utils/batch_pipeline/contracts.py:150-159. See also backend-go/docs/contracts/batch.md:84-85.
func jobView(segment string, snap docstore.Snapshot) (shadow.PythonJob, error) {
	job := shadow.PythonJob{SegmentID: segment, Exists: snap.Exists, UpdateTime: snap.UpdateTime}
	if !snap.Exists {
		return job, nil
	}
	fields := snap.Fields
	if !optionalField[int64](fields, "attempt") || !optionalField[[]any](fields, "provider_attempts") ||
		!validNumberFields(fields, "capture_at", "duration_seconds", "measured_held_vad_speech_seconds") {
		return shadow.PythonJob{}, errUnreadable
	}
	job.OwnerID = field[string](fields, "owner_id")
	job.State = field[string](fields, "state")
	job.Route = jobRoute(fields)
	job.CaptureAt = number(fields["capture_at"])
	job.DurationSeconds = number(fields["duration_seconds"])
	job.Attempt = int(field[int64](fields, "attempt"))
	// Count stored attempts only. Python's legacy intent fallback is described at
	// backend/utils/batch_pipeline/provider_stt.py:141-159. A synthesized attempt is not a stored receipt.
	// The list field is named in backend/utils/batch_pipeline/vendor_route_contracts.py:382.
	job.VendorAttempts = len(field[[]any](fields, "provider_attempts"))
	// backend/utils/batch_pipeline/contracts.py:330-343 distinguishes unavailable evidence from zero.
	job.HeldSpeechSeconds = optionalNumber(fields["measured_held_vad_speech_seconds"])
	job.Held = disposition(job.State) == speechHeld
	job.ResultDigest = resultDigest(fields)
	return job, nil
}

func jobRoute(fields map[string]any) string {
	// The explicit provider route can differ from the original policy (backend/utils/batch_pipeline/
	// provider_stt_admission.py:134-156). Ordinary GPU work stores its route in the frozen policy
	// (backend/utils/batch_pipeline/scheduler.py:448-480 and backend/config/policy/batch.py:67-70).
	if fields["stt_route"] != nil {
		return field[string](field[map[string]any](fields, "stt_route"), "stt_route")
	}
	return field[string](field[map[string]any](fields, "policy"), "stt_route")
}

func resultDigest(fields map[string]any) string {
	// backend/utils/batch_pipeline/scheduler.py:1027 and backend/utils/batch_pipeline/contracts.py:347-360
	// store a WorkResult under result. Hash the opaque reference with its outcome before returning.
	result := field[map[string]any](fields, "result")
	uri := field[string](result, "result_uri")
	outcome := field[string](result, "outcome")
	// WorkResult validates the UTF-8 byte limit and the closed WorkOutcome set.
	if uri == "" || len(uri) > 2048 {
		return ""
	}
	if _, present := result["segment_id"]; present && field[string](result, "segment_id") != field[string](fields, "segment_id") {
		return ""
	}
	switch outcome {
	case "success", "silence", "no_recoverable_speech":
	default:
		return ""
	}
	sum := sha256.Sum256([]byte(uri + outcome))
	return hex.EncodeToString(sum[:])
}

// backend/utils/batch_pipeline/merge.py:947-961 and backend-go/docs/contracts/batch.md:88
// describe the result-log entry. Nullable identifiers are represented by empty strings in the port.
func resultView(segment string, snap docstore.Snapshot) (shadow.PythonResult, error) {
	result := shadow.PythonResult{SegmentID: segment, Exists: snap.Exists, UpdateTime: snap.UpdateTime}
	if !snap.Exists {
		return result, nil
	}
	fields := snap.Fields
	if !optionalField[int64](fields, "log_sequence") || !validNumberFields(fields, "committed_at") {
		return shadow.PythonResult{}, errUnreadable
	}
	result.PreviousSegmentID = field[string](fields, "previous_segment_id")
	result.ConversationID = field[string](fields, "conversation_id")
	result.LogSequence = field[int64](fields, "log_sequence")
	if result.LogSequence > 1 && result.PreviousSegmentID == "" {
		return shadow.PythonResult{}, errUnreadable
	}
	result.LateCapture = field[bool](fields, "late_capture")
	result.CommittedAt = number(fields["committed_at"])
	return result, nil
}

func field[T any](fields map[string]any, name string) T {
	if value, ok := fields[name].(T); ok {
		return value
	}
	var zero T
	return zero
}

// Missing and null optional fields use the port's zero or nil representation.
// A present value with the wrong wire type cannot provide evidence.
func optionalField[T any](fields map[string]any, name string) bool {
	value := fields[name]
	_, ok := value.(T)
	return value == nil || ok
}

func validNumberFields(fields map[string]any, names ...string) bool {
	for _, name := range names {
		if _, ok := firestoreNumber(fields[name]); fields[name] != nil && !ok {
			return false
		}
	}
	return true
}

func number(value any) float64 {
	n, _ := firestoreNumber(value)
	return n
}

func optionalNumber(value any) *float64 {
	n, ok := firestoreNumber(value)
	if !ok {
		return nil
	}
	return &n
}

func firestoreNumber(value any) (float64, bool) {
	switch n := value.(type) {
	case int64:
		return float64(n), true
	case float64:
		if !math.IsNaN(n) && !math.IsInf(n, 0) {
			return n, true
		}
	}
	return 0, false
}

func ledgerView(contentID string, fields map[string]any) shadow.LedgerRow {
	// backend/database/batch_pipeline_intake.py:349-370 writes the ledger envelope.
	// backend/database/batch_pipeline_projection.py:1519 writes usage_committed_seconds on settlement.
	batch := field[map[string]any](fields, "batch_pipeline")
	return shadow.LedgerRow{
		ContentKey:            contentID,
		CreatedAt:             field[time.Time](fields, "created_at"),
		SegmentIDs:            segmentIDs(field[[]any](batch, "segment_ids")),
		Namespace:             field[string](batch, "namespace"),
		Protocol:              field[string](fields, "dispatch_protocol"),
		UsageCommittedSeconds: optionalNumber(fields["usage_committed_seconds"]),
		Status:                field[string](fields, "status"),
	}
}

func segmentIDs(raw []any) []string {
	if raw == nil {
		return nil
	}
	ids := make([]string, len(raw))
	for i, value := range raw {
		id, ok := value.(string)
		if !ok || id == "" {
			return nil
		}
		ids[i] = id
	}
	return ids
}
