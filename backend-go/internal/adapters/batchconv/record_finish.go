package batchconv

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Only the final replacement may consume the request. Earlier replacements
// have committed and the session lock keeps the admitted seal stable.
type recordCompletion struct {
	recordingSession string
	revision         int64
	stop             *session.Finish
	silent           bool
	promoted         bool
	wholeSpeech      bool
}

func completion(row session.Session) recordCompletion {
	var revision int64
	if row.Drained {
		for _, r := range row.RecordRanges {
			revision = max(revision, r.Revision)
		}
	}
	return recordCompletion{revision: revision, stop: row.Finish, silent: true}
}

func finishSource(m rules.AssignmentRow) session.RecordRow {
	hold := value[map[string]any](m, "sync_processing_hold")
	r := session.RecordRow{
		ID: value[string](m, "id"), Status: value[string](m, "status"), LaneOwner: value[string](m, "record_lane_owner"),
		Recording: m["recording"] == true, ManualEnd: session.Truthy(m["v3_manual_end"]),
		ManualEndRequested: session.Truthy(m["v3_manual_end_requested"]),
		FinishWindowID:     value[string](m, "v3_finish_no_pointer_window_id"), FinishRecording: m["v3_finish_no_pointer_recording"] == true,
		FinishedAt: value[time.Time](m, "finished_at"), PendingSince: value[time.Time](m, "v3_pending_since"),
		UploadRevision: session.IntOf(m["record_upload_revision"]), SealedAt: session.FloatOf(m["record_sealed_at"]),
		ProjectionRevision: session.IntOf(m["record_projection_revision"]).Value,
		ReadyRevision:      session.IntOf(m["v3_native_manual_ready_revision"]),
		FinalizationJobID:  value[string](m, "finalization_job_id"), FinalizationRevision: session.IntOf(m["finalization_revision"]),
		AudioClosed: m["record_audio_closed"] == true, PrivateCloudSync: m["private_cloud_sync_enabled"] == true,
		ProtectionLevel: value[string](m, "data_protection_level"), MergedInto: value[string](m, "sync_merged_into"),
		AudioPartial: session.Truthy(m["record_audio_partial"]), UploadFailed: session.Truthy(m["record_upload_failed"]),
		UploadSessions: session.Truthy(m["record_upload_sessions"]), Locked: session.Truthy(m["is_locked"]),
		Deleted: session.Truthy(m["deleted"]), Discarded: session.Truthy(m["discarded"]), CustomSTT: session.Truthy(m["uses_custom_stt"]),
		Retained:     session.RetainedCapture(m),
		NotesWritten: session.Truthy(hold["full_snapshot"]) || session.Truthy(m["summary_output_present"]) || session.Truthy(m["summary_completed_at"]),
	}
	if session.Truthy(m["v3_native_manual_stop"]) {
		intent := value[map[string]any](m, "v3_native_manual_stop")
		r.Intent = &session.FinishIntent{JobID: value[string](intent, "job_id"), Revision: session.IntOf(intent["revision"]), FinishedAt: value[time.Time](intent, "finished_at")}
	}
	return r
}

func finishWindow(m rules.AssignmentRow) session.FinishWindow {
	w := session.FinishWindow{
		StartedAt: value[time.Time](m, "started_at"), FinishedAt: value[time.Time](m, "finished_at"),
		Status: value[string](m, "status"), TileState: value[string](m, "tile_state"),
		Derived: session.Truthy(m["v3_derived"]), Recording: session.Truthy(m["recording"]), HomeHidden: session.Truthy(m["home_hidden"]),
		Deleted: session.Truthy(m["deleted"]), Discarded: session.Truthy(m["discarded"]), Locked: session.Truthy(m["is_locked"]),
	}
	for _, id := range value[[]any](m, "v3_recording_ids") {
		if s, ok := id.(string); ok {
			w.RecordingIDs = append(w.RecordingIDs, s)
		}
	}
	return w
}

func (c recordCompletion) apply(m rules.AssignmentRow, id string, now time.Time, window func(string) (session.FinishWindow, error)) error {
	r := finishSource(m)
	if !r.UploadRevision.Is(c.revision) || !r.AudioClosed || r.UploadSessions || r.SealedAt <= 0 {
		return nil
	}
	if r.Intent != nil {
		f := c.stop
		if f == nil || f.UploadRevision != c.revision || f.JobID != r.Intent.JobID || !r.Intent.Revision.Is(f.Revision) || r.ID != id {
			return nil
		}
		if p, ok := session.NewReadyPatch(r, c.revision, f.SealedAt, now); ok {
			m["v3_native_manual_ready_revision"] = p.ReadyRevision
			m["v3_native_manual_ready_proof"] = map[string]any{"seal": p.Proof.Seal, "intent": m["v3_native_manual_stop"]}
			m["v3_manual_end"], m["v3_pending"], m["v3_pending_since"] = true, true, p.PendingSince
		}
		return nil
	}
	// live_projection also honors an untargeted request when a single
	// speech unit replaced the whole recording. Keep the same safety checks.
	if c.wholeSpeech && r.MergedInto == "" {
		r.FinishRecording = true
	}
	p, err := session.RequestedFinish(r, id, c.silent, session.FinishUnit{InputRevision: session.IntValue(c.revision)}, now, window)
	if p.ClearRequest {
		m["v3_manual_end_requested"] = false
	}
	if p.Promote {
		m["v3_manual_end"], m["v3_pending"], m["v3_pending_since"] = true, true, p.PendingSince
		if p.Empty {
			m["v3_manual_finish_empty"] = true
		}
	}
	return err
}

// Publish the session revision with the last unit so a lost SQL receipt
// cannot replay an already committed replacement. A device upload may
// own its own revision on this row. Leave that binding untouched.
func (req RecordRequest) targetWrite(plan *rules.AssignmentPlan, stored rules.AssignmentRow, reader recordReader) (rules.AssignmentWrite, error) {
	write, ok := plan.Changes["conversations/"+req.Plan.Binding.TargetID]
	if !ok || len(plan.Changes) != 1 || len(plan.Additional) != 0 || plan.Created || write.Operation != "update" {
		return rules.AssignmentWrite{}, ErrRecordRollover
	}
	if req.sessionRevision > 0 && stored[sessionBinding] == nil && value[int64](stored, "sync_batch_session_revision") >= req.sessionRevision {
		plan.RepeatOnly = true
		return rules.AssignmentWrite{}, nil
	}
	planned := write.Fields
	words := planned["has_content"] == true
	if req.Plan.Span.TerminalEmptyOutcome != "" && words {
		planned["record_transcription_empty"] = stored["record_transcription_empty"]
	}
	if req.completion == nil {
		return write, nil
	}
	if stored[sessionBinding] == nil {
		planned["sync_batch_session_revision"] = req.sessionRevision
	}
	if req.completion.revision == 0 {
		return write, nil
	}
	req.completion.silent = req.completion.silent && !words
	window := func(id string) (session.FinishWindow, error) {
		row, err := reader.document("conversations/" + id)
		return finishWindow(row), err
	}
	if err := req.completion.apply(planned, req.Plan.Binding.TargetID, req.Plan.Now, window); err != nil {
		return rules.AssignmentWrite{}, err
	}
	req.completion.publishLanded(planned)
	req.completion.promoted = stored["v3_manual_end"] != true && planned["v3_manual_end"] == true
	return write, nil
}

func (c recordCompletion) publishLanded(planned rules.AssignmentRow) {
	if c.recordingSession == "" {
		return
	}
	r := finishSource(planned)
	if c.revision <= 0 || !r.UploadRevision.Is(c.revision) || !r.AudioClosed || r.UploadSessions || r.SealedAt <= 0 ||
		r.AudioPartial || r.UploadFailed || r.Deleted || r.Retained || r.Discarded || r.MergedInto != "" {
		return
	}
	planned["record_units_landed_seal_at"] = planned["record_sealed_at"]
	state := "words_saved"
	if c.silent {
		state = "silent"
	}
	stampRecording(planned, state, c.recordingSession)
}
