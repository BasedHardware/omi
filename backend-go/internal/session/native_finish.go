package session

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"
	"time"
)

// The native Finish proof checks are a port of Python
// database/batch_pipeline_native_finish.py and the row checks it calls
// (utils/sync/capture_end.seal_barrier, utils/conversations/v3/policy.native_manual_binding,
// utils/conversations/v3/live.active). Field comments name the document field
// and say whether the check reads it literally or by truthiness. One
// deliberate difference: Python's == treats True as 1, so a boolean revision
// can match an integer one there; here a revision matches only an integer.

// ErrRetained refuses processing without treating the recording as deleted.
var ErrRetained = errors.New("session: retained without transcription")

// RetainedCapture mirrors Python capture_retention.RETAINED_AT, including null.
func RetainedCapture(fields map[string]any) bool {
	_, present := fields["retained_without_transcription_at"]
	return present
}

// RecordLaneOwner is the record lane that owns a native recording's custody.
const RecordLaneOwner = "batch_live_v1"

// InitialFinishChecks is the number of copy inspections before hourly backoff.
const InitialFinishChecks = 3

// MaxFinishWindowIdle is the v3 window cap: an open window idle for longer is not in progress.
const MaxFinishWindowIdle = 2 * time.Hour

// FinishIntent is the explicit stop the client sent (v3_native_manual_stop).
type FinishIntent struct {
	JobID      string
	Revision   Int
	FinishedAt time.Time
}

func (f *FinishIntent) same(o *FinishIntent) bool {
	if f == nil || o == nil {
		return f == nil && o == nil
	}
	return f.JobID == o.JobID && f.Revision == o.Revision && sameTime(f.FinishedAt, o.FinishedAt)
}

// ReadyProof binds a ready revision to the seal and intent it was proven against.
type ReadyProof struct {
	Seal   float64
	Intent *FinishIntent
}

// FinishStamp is the server stamp written when Finish was requested (v3_finish_requested).
type FinishStamp struct {
	At time.Time
}

// RecordRow holds the fields of the recording conversation the Finish checks read.
type RecordRow struct {
	Retained bool // retained_without_transcription_at exists, regardless of value
	ID       string
	Status   string
	// Intent is v3_native_manual_stop: nil when falsy, an empty intent when not a map.
	Intent               *FinishIntent
	FinalizationJobID    string // finalization_job_id
	FinalizationRevision Int    // finalization_revision
	FinishedAt           time.Time
	PendingSince         time.Time   // v3_pending_since
	ReadyRevision        Int         // v3_native_manual_ready_revision
	ReadyProof           *ReadyProof // v3_native_manual_ready_proof
	UploadRevision       Int         // record_upload_revision
	ProjectionRevision   int64       // record_projection_revision; zero when falsy
	SealedAt             float64     // record_sealed_at; zero unless a number
	LaneOwner            string      // record_lane_owner
	FinishStamp          *FinishStamp
	FinishWindowID       string // v3_finish_no_pointer_window_id
	ProtectionLevel      string // data_protection_level
	MergedInto           string // sync_merged_into

	// Literal booleans: set only when the field is exactly true.
	Recording        bool // recording
	ManualEnd        bool // v3_manual_end
	AudioClosed      bool // record_audio_closed
	PrivateCloudSync bool // private_cloud_sync_enabled
	FinishRecording  bool // v3_finish_no_pointer_recording

	// Truthy fields: set by Truthy on the stored value.
	ManualEndRequested bool // v3_manual_end_requested
	AudioPartial       bool // record_audio_partial
	UploadFailed       bool // record_upload_failed
	UploadSessions     bool // record_upload_sessions
	Locked             bool // is_locked
	Deleted            bool // deleted
	Discarded          bool // discarded
	CustomSTT          bool // uses_custom_stt
	// NotesWritten is a full snapshot under sync_processing_hold, or a truthy
	// summary_output_present or summary_completed_at.
	NotesWritten bool
}

// FinishUnit holds the fields of one batch unit's job document.
type FinishUnit struct {
	InputRevision       Int     // v3_native_manual_input_revision
	LegacyInputRevision Int     // record_input_upload_revision
	SealedAt            float64 // record_sealed_at
	OwnerID             string
	PrivacyGeneration   Int
	Result              json.RawMessage
	CaptureAt           *float64
	Identity            *FinishIdentity // native_finish_identity
	// ProviderSettled is a provider_intent.settled_at that is not null;
	// ProviderFailed is a truthy provider_intent.failure.
	ProviderSettled, ProviderFailed bool
	ProviderService                 string
	// LastAttemptOutcome is provider_attempts[-1].outcome; empty means "ok".
	LastAttemptOutcome string
	// STTRoute is stt_route.stt_route; empty means unset.
	STTRoute         string
	AdmittedPriority Int
	Priority         Int
}

// ProjectionEntry holds the fields of one unit's result document.
type ProjectionEntry struct {
	Result          json.RawMessage
	OwnerKey        string
	SegmentID       string
	CaptureAt       *float64
	ProjectionState string
	Redriven        bool     // projection_redriven_at is truthy
	Parts           []string // keys of projection_parts
	PartCount       Int      // projection_part_count
}

// Receipt is one destination receipt a projection produced.
type Receipt struct {
	State          string
	ConversationID string
	Disposition    string
	PrivacyReason  string
	SizeRollover   bool // size_rollover_outputs is truthy
	SpeechSeconds  float64
}

// RecordBinding is the projection binding of a native recording's upload.
type RecordBinding struct {
	OwnerID              string
	PrivacyGeneration    int64
	TargetConversationID string
	ContentID            string
	JobID                string
}

// OwnerKey is the hashed owner identity a result document carries.
func OwnerKey(ownerID string) string {
	sum := sha256.Sum256([]byte(ownerID))
	return hex.EncodeToString(sum[:])
}

// UploadRevision returns the sealed upload revision admission recorded on a
// unit. The current row's revision never stands in for it.
func UploadRevision(job FinishUnit) (int64, bool) {
	explicit, ok := job.InputRevision.Positive()
	if !ok {
		return 0, false
	}
	if !job.LegacyInputRevision.Missing() && !job.LegacyInputRevision.Is(explicit) {
		return 0, false
	}
	return explicit, true
}

// UnitMatches reports whether a sibling unit landed from the same sealed upload and owner.
func UnitMatches(job FinishUnit, entry ProjectionEntry, binding RecordBinding, sibling string, revision int64, sealedAt float64) bool {
	got, ok := UploadRevision(job)
	if !ok || got != revision || job.SealedAt != sealedAt || job.OwnerID != binding.OwnerID ||
		!job.PrivacyGeneration.Is(binding.PrivacyGeneration) || !present(job.Result) || !sameJSON(job.Result, entry.Result) ||
		entry.OwnerKey != OwnerKey(binding.OwnerID) || entry.SegmentID != sibling || !sameFloat(entry.CaptureAt, job.CaptureAt) ||
		(entry.ProjectionState != "ready" && entry.ProjectionState != "completed") || entry.Redriven {
		return false
	}
	if len(entry.Parts) == 0 && entry.PartCount.Missing() {
		return true
	}
	count, ok := entry.PartCount.Positive()
	if !ok || count != int64(len(entry.Parts)) {
		return false
	}
	for i := range count {
		if !slices.Contains(entry.Parts, strconv.FormatInt(i, 10)) {
			return false
		}
	}
	return true
}

// ReceiptsMatch reports whether every original destination receipt landed
// ready on the target, before donor redirects are followed.
func ReceiptsMatch(target string, receipts []Receipt) bool {
	return len(receipts) > 0 && !slices.ContainsFunc(receipts, func(r Receipt) bool {
		return r.State != "ready" || r.ConversationID != target || r.Disposition != "" || r.PrivacyReason != "" || r.SizeRollover
	})
}

// ManualProof is the promotion that binds manual notes to a sealed upload.
type ManualProof struct {
	ReadyRevision int64
	Proof         ReadyProof
}

// NewManualProof builds the proof for the row's current intent.
func NewManualProof(row RecordRow, uploadRevision int64, sealedAt float64) ManualProof {
	return ManualProof{ReadyRevision: uploadRevision, Proof: ReadyProof{Seal: sealedAt, Intent: row.Intent}}
}

// apply returns the row as it reads after the proof is written.
func (p ManualProof) apply(row RecordRow) RecordRow {
	row.ManualEnd = true
	row.ReadyRevision = IntValue(p.ReadyRevision)
	proof := p.Proof
	row.ReadyProof = &proof
	return row
}

// ReadyPatch promotes a completed native recording to manual end and pending.
type ReadyPatch struct {
	ManualProof
	PendingSince time.Time
}

// NewReadyPatch returns the promotion for a sealed upload whose units all
// landed, or false when the row is already promoted, still open, or would not
// bind manual notes after the write.
func NewReadyPatch(row RecordRow, uploadRevision int64, sealedAt float64, now time.Time) (ReadyPatch, bool) {
	if !row.ReadyRevision.Missing() || row.ManualEnd || SealBarrier(row) != SealReady {
		return ReadyPatch{}, false
	}
	patch := ReadyPatch{ManualProof: NewManualProof(row, uploadRevision, sealedAt), PendingSince: row.PendingSince}
	if patch.PendingSince.IsZero() {
		patch.PendingSince = now
	}
	if _, ok := NativeManualBinding(patch.apply(row), ""); !ok {
		return ReadyPatch{}, false
	}
	return patch, true
}

// Barrier names why a row cannot yet carry a seal proof.
type Barrier string

const (
	// SealReady means the row itself allows a seal proof.
	SealReady Barrier = ""
	// SealAbsent means the row is not in the record lane.
	SealAbsent Barrier = "absent"
	// SealRecordOpen means the record barrier is not closed.
	SealRecordOpen Barrier = "record_open"
	// SealTranscriptPending means no record text has been projected.
	SealTranscriptPending Barrier = "transcript_pending"
	// SealNotesWritten means notes already exist.
	SealNotesWritten Barrier = "notes_written"
)

// SealBarrier is the row-only half of the seal proof: a completed record-lane
// row whose barrier is closed, with record text projected and no notes yet.
func SealBarrier(row RecordRow) Barrier {
	switch {
	case row.Retained || row.LaneOwner != RecordLaneOwner:
		return SealAbsent
	case row.Status != "completed" || !row.AudioClosed || row.AudioPartial || row.UploadSessions || row.UploadFailed:
		return SealRecordOpen
	case row.ProjectionRevision == 0:
		return SealTranscriptPending
	case row.NotesWritten:
		return SealNotesWritten
	}
	return SealReady
}

// ManualBinding identifies the sealed upload and stop that manual notes bind to.
type ManualBinding struct {
	RecordingID          string
	UploadRevision       int64
	SealedAt             float64
	FinishedAt           time.Time
	FinalizationRevision int64
}

// NativeManualBinding binds manual notes to the same sealed upload and
// explicit stop that completed projection. recordingID defaults to the row ID.
func NativeManualBinding(row RecordRow, recordingID string) (ManualBinding, bool) {
	if recordingID == "" {
		recordingID = row.ID
	}
	intent := row.Intent
	upload, uploadOK := row.ReadyRevision.Positive()
	finalization, finalizationOK := row.FinalizationRevision.Positive()
	if row.Retained || recordingID == "" || strings.Contains(recordingID, "/") || intent == nil || row.FinishedAt.IsZero() ||
		!sameTime(intent.FinishedAt, row.FinishedAt) || intent.JobID == "" || intent.JobID != row.FinalizationJobID ||
		!finalizationOK || !intent.Revision.Is(finalization) || !uploadOK || !row.UploadRevision.Is(upload) ||
		!finite(row.SealedAt) || row.SealedAt <= 0 || row.ReadyProof == nil || row.ReadyProof.Seal != row.SealedAt ||
		!row.ReadyProof.Intent.same(intent) || !row.Recording || !row.ManualEnd || row.Status != "completed" ||
		row.LaneOwner != RecordLaneOwner || !row.AudioClosed || !row.PrivateCloudSync ||
		(row.ProtectionLevel != "standard" && row.ProtectionLevel != "enhanced") ||
		row.Deleted || row.Discarded || row.MergedInto != "" || row.Locked || row.CustomSTT ||
		row.UploadSessions || row.UploadFailed || row.AudioPartial {
		return ManualBinding{}, false
	}
	return ManualBinding{RecordingID: recordingID, UploadRevision: upload, SealedAt: row.SealedAt,
		FinishedAt: row.FinishedAt, FinalizationRevision: finalization}, true
}

// FinishWindow holds the fields of the live window a no-pointer Finish named.
type FinishWindow struct {
	StartedAt, FinishedAt                              time.Time
	Status, TileState                                  string
	Derived, Recording, HomeHidden, Deleted, Discarded bool
	Locked                                             bool
	RecordingIDs                                       []string
}

// Active reports whether the window is an open v3 live window with activity
// inside MaxFinishWindowIdle.
func (w FinishWindow) Active(now time.Time) bool {
	if !w.Derived || w.Status != "in_progress" || w.TileState != "live" || w.Recording || w.HomeHidden ||
		w.Deleted || w.Discarded {
		return false
	}
	last := w.FinishedAt
	if last.IsZero() {
		last = w.StartedAt
	}
	return !last.IsZero() && !last.Before(now.Add(-MaxFinishWindowIdle))
}

// FinishPatch is the change a requested Finish makes to its recording row.
type FinishPatch struct {
	// ClearRequest withdraws v3_manual_end_requested.
	ClearRequest bool
	// Promote sets v3_manual_end and v3_pending with PendingSince.
	Promote      bool
	PendingSince time.Time
	// Empty marks the promotion as v3_manual_finish_empty.
	Empty bool
}

// Changed reports whether the patch writes anything.
func (p FinishPatch) Changed() bool { return p.ClearRequest || p.Promote }

// RequestedFinish decides a Finish the client requested without a pointer,
// once the recording's whole-record projection lands. window loads the named
// window; it is called only for a silent recording that names one.
func RequestedFinish(row RecordRow, recordingID string, silent bool, job FinishUnit, now time.Time,
	window func(id string) (FinishWindow, error)) (FinishPatch, error) {
	if row.Retained || row.Intent != nil || (row.FinishWindowID == "" && !row.FinishRecording) || !row.ManualEndRequested ||
		row.ManualEnd || row.AudioPartial || row.UploadFailed || row.Locked || row.ProtectionLevel == "private" ||
		!requestedRevisionMatches(row, job) {
		return FinishPatch{}, nil
	}
	if row.MergedInto != "" {
		// A redirect proves custody, but the survivor may hold speech beyond this recording's cut.
		return FinishPatch{ClearRequest: row.FinishRecording}, nil
	}
	if row.Deleted || !row.Recording || row.Status != "completed" || row.FinishedAt.IsZero() {
		return FinishPatch{}, nil
	}
	switch {
	case silent && row.FinishWindowID == "":
		if row.Discarded {
			return FinishPatch{ClearRequest: true}, nil
		}
	case silent:
		w, err := window(row.FinishWindowID)
		if err != nil {
			return FinishPatch{}, err
		}
		if row.Discarded || !w.Active(now) || w.Locked || (!w.FinishedAt.IsZero() && row.FinishedAt.Before(w.FinishedAt)) ||
			!slices.Contains(w.RecordingIDs, recordingID) {
			return FinishPatch{ClearRequest: true}, nil
		}
	case row.Discarded || row.ProjectionRevision == 0:
		return FinishPatch{}, nil
	}
	since := row.PendingSince
	if since.IsZero() {
		since = now
	}
	return FinishPatch{Promote: true, PendingSince: since, Empty: silent}, nil
}

// requestedRevisionMatches compares the unit's admitted upload revision, or
// its raw legacy revision when no admitted revision is valid, with the row.
func requestedRevisionMatches(row RecordRow, job FinishUnit) bool {
	if revision, ok := UploadRevision(job); ok {
		return row.UploadRevision.Is(revision)
	}
	legacy := job.LegacyInputRevision
	return legacy.Missing() || (legacy.Kind == IntInteger && row.UploadRevision.Is(legacy.Value))
}
