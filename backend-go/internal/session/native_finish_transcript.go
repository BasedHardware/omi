package session

import (
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strings"
	"time"
)

// The first whole-record transcript receipt on the revision-scoped
// finalization job. A port of Python database/native_finish_transcript.py;
// the Firestore reads, server timestamps and metrics stay with the adapter.

// TranscriptState is the state of a native Finish transcript receipt.
type TranscriptState string

const (
	// TranscriptPending waits for the first whole-record transcript.
	TranscriptPending TranscriptState = "pending"
	// TranscriptPendingMissingStamp waits without a usable Finish intent stamp.
	TranscriptPendingMissingStamp TranscriptState = "pending_missing_intent_stamp"
	// TranscriptLanded is a durable whole-record transcript.
	TranscriptLanded TranscriptState = "transcript"
	// TranscriptEmpty is a Finish whose record held no speech.
	TranscriptEmpty TranscriptState = "empty"
	// TranscriptTerminalFailure is a Finish that will not produce a whole-record transcript.
	TranscriptTerminalFailure TranscriptState = "terminal_failure"
	// TranscriptMissingStamp is a transcript whose intent stamp no longer matches the row.
	TranscriptMissingStamp TranscriptState = "missing_intent_stamp"
	// TranscriptUnsupportedLane is a transcript from mixed or unsupported speech lanes.
	TranscriptUnsupportedLane TranscriptState = "unsupported_lane"
	// TranscriptMissingPriority is a transcript whose units lack a valid priority.
	TranscriptMissingPriority TranscriptState = "missing_priority"
)

func (s TranscriptState) pending() bool {
	return s == TranscriptPending || s == TranscriptPendingMissingStamp
}

// FinishIdentity is the finalization job and revision a native Finish bound
// to its units at admission (native_finish_identity).
type FinishIdentity struct {
	JobID    string `json:"job_id"`
	Revision int64  `json:"revision"`
}

// TranscriptReceipt is native_finish_transcript on the finalization job.
// Lane and Priority are set only on a landed transcript.
type TranscriptReceipt struct {
	State    TranscriptState
	IntentAt time.Time
	Lane     string
	Priority string
}

// PendingTranscript opens the receipt when the finalization job is written.
// The intent time is kept only when the stamp is timezone-aware and not in the future.
func PendingTranscript(stamp *FinishStamp, now time.Time) TranscriptReceipt {
	if stamp == nil || stamp.At.IsZero() || stamp.At.After(now) {
		return TranscriptReceipt{State: TranscriptPendingMissingStamp}
	}
	return TranscriptReceipt{State: TranscriptPending, IntentAt: stamp.At}
}

// TranscriptIdentity returns the Finish identity when the row's intent names
// its current finalization job, revision and finish time.
func TranscriptIdentity(row RecordRow) (FinishIdentity, bool) {
	intent := row.Intent
	if row.Retained || intent == nil || intent.JobID == "" || strings.Contains(intent.JobID, "/") || intent.JobID != row.FinalizationJobID {
		return FinishIdentity{}, false
	}
	revision, ok := intent.Revision.Positive()
	if !ok || !row.FinalizationRevision.Is(revision) || !sameTime(intent.FinishedAt, row.FinishedAt) {
		return FinishIdentity{}, false
	}
	return FinishIdentity{JobID: intent.JobID, Revision: revision}, true
}

// MatchesSeal reports whether a closed, unmerged record row and every unit
// carry the same sealed upload revision.
func MatchesSeal(row RecordRow, jobs []FinishUnit) bool {
	revision, ok := row.UploadRevision.Positive()
	if row.Retained || !ok || row.SealedAt == 0 || row.LaneOwner != RecordLaneOwner || !row.AudioClosed || row.Deleted ||
		row.AudioPartial || row.UploadFailed || row.UploadSessions || row.MergedInto != "" {
		return false
	}
	return !slices.ContainsFunc(jobs, func(job FinishUnit) bool {
		return !job.InputRevision.Is(revision) || job.SealedAt != row.SealedAt
	})
}

// Lane is the speech lane a unit's transcript came from: "soniox", "gpu" or "unsupported".
func Lane(job FinishUnit) string {
	if job.ProviderSettled && !job.ProviderFailed {
		if job.ProviderService == "soniox" && (job.LastAttemptOutcome == "" || job.LastAttemptOutcome == "ok") {
			return "soniox"
		}
		return "unsupported"
	}
	if job.STTRoute == "" || job.STTRoute == "parakeet" {
		return "gpu"
	}
	return "unsupported"
}

// RecordIdentity derives a recording's content ID and first unit ID.
func RecordIdentity(uid, conversationID string) (content, first string) {
	sum := sha256.Sum256([]byte("record-v1:" + uid + ":" + conversationID))
	content = hex.EncodeToString(sum[:])
	sum = sha256.Sum256([]byte(content + ":0"))
	return content, hex.EncodeToString(sum[:])
}

// TranscriptTarget returns the finalization job whose receipt the projection
// must read, when every unit carries the row's Finish identity and the binding
// is the row's whole-record upload.
func TranscriptTarget(binding RecordBinding, row RecordRow, jobs []FinishUnit) (FinishIdentity, bool) {
	finish, ok := TranscriptIdentity(row)
	if !ok || len(jobs) == 0 || slices.ContainsFunc(jobs, func(job FinishUnit) bool {
		return job.Identity == nil || *job.Identity != finish
	}) {
		return FinishIdentity{}, false
	}
	content, _ := RecordIdentity(binding.OwnerID, binding.TargetConversationID)
	if binding.ContentID != content || binding.JobID != "bp_"+content {
		return FinishIdentity{}, false
	}
	return finish, true
}

// FinalizationJob holds the finalization job fields the receipt is fenced on.
type FinalizationJob struct {
	UID            string
	ConversationID string
	Revision       Int // finalization_revision
	Outcome        string
	Receipt        *TranscriptReceipt
}

func priorityName(priority int64) string {
	switch priority {
	case 0:
		return "fresh"
	case 1:
		return "recent"
	default:
		return "deep"
	}
}

// SettleTranscript returns the receipt to write for state, or false when the
// job is not this Finish's pending server batch capture. A landed transcript
// is checked against the row's intent stamp, a single supported lane and
// valid unit priorities, and is downgraded to the state naming the first gap.
func SettleTranscript(binding RecordBinding, finish FinishIdentity, job FinalizationJob, row RecordRow,
	speech []FinishUnit, state TranscriptState) (TranscriptReceipt, bool) {
	if row.Retained || job.UID != binding.OwnerID || job.ConversationID != binding.TargetConversationID || !job.Revision.Is(finish.Revision) ||
		job.Outcome != "server_batch_capture" || job.Receipt == nil || !job.Receipt.State.pending() {
		return TranscriptReceipt{}, false
	}
	out := *job.Receipt
	out.State = state
	if state != TranscriptLanded {
		return out, true
	}
	lane := ""
	for _, unit := range speech {
		switch got := Lane(unit); {
		case lane == "":
			lane = got
		case got != lane:
			lane = "mixed"
		}
	}
	priority := int64(-1)
	for _, unit := range speech {
		value := unit.Priority
		if unit.AdmittedPriority.Kind != IntAbsent {
			value = unit.AdmittedPriority
		}
		if value.Kind != IntInteger || value.Value < 0 || value.Value > 2 {
			priority = -2
			break
		}
		priority = max(priority, value.Value)
	}
	switch {
	case out.IntentAt.IsZero() || row.FinishStamp == nil || !row.FinishStamp.At.Equal(out.IntentAt):
		out.State = TranscriptMissingStamp
	case lane != "soniox" && lane != "gpu":
		out.State = TranscriptUnsupportedLane
	case priority < 0:
		out.State = TranscriptMissingPriority
	default:
		out.Lane, out.Priority = lane, priorityName(priority)
	}
	return out, true
}

// TranscriptLatency is the time from Finish intent to the commit that landed
// the transcript. Only the committer of a landed transcript observes it.
func TranscriptLatency(receipt TranscriptReceipt, commit time.Time) (time.Duration, bool) {
	if receipt.State != TranscriptLanded || receipt.IntentAt.IsZero() || commit.IsZero() || commit.Before(receipt.IntentAt) {
		return 0, false
	}
	return commit.Sub(receipt.IntentAt), true
}
