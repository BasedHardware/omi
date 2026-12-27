package batchconv

import (
	"context"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// RepairFinish honors only an existing request on the original sealed recording.
// Do not run transcript replacement, notification or summary dispatch again.
func (w RecordWriter) RepairFinish(ctx context.Context, a queue.Admitting, row session.Session, parts []session.FinishPart) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	if a.Tenant() != row.UID {
		return false, docstore.ErrOwnerMismatch
	}
	target := row.ConversationID
	ref, refErr := docstore.Doc("users", row.UID, "conversations", target)
	if refErr != nil {
		return false, refErr
	}
	done := false
	writeErr := w.tx(ctx, a, "record", func(tx *docstore.Tx) error {
		done = false
		read := w.newRecordReader(tx, "record", row.UID, map[string]map[string]any{}, nil, RecordBinding{Native: true, TargetID: target})
		deleted, err := read.document("deleted_conversations/" + target)
		if err != nil || deleted != nil {
			return err
		}
		m, err := read.document("conversations/" + target)
		if err != nil || m == nil {
			return err
		}
		fields, ok, err := w.finishFields(row, parts, m, read)
		if err != nil || !ok {
			return err
		}
		done = true
		if len(fields) == 0 {
			return nil
		}
		w.count("record", "write", 1)
		return tx.Update(ref, fields)
	})
	return done, writeErr
}

func (w RecordWriter) finishFields(row session.Session, parts []session.FinishPart, m rules.AssignmentRow, read recordReader) (map[string]any, bool, error) {
	r := finishSource(m)
	c := completion(row)
	if !repairable(r, c.revision, row.ConversationID) || m[sessionBinding] != nil || value[int64](m, "sync_batch_session_revision") > max(row.Revision, 1) {
		return nil, false, nil
	}
	if r.ManualEnd {
		return nil, value[int64](m, "sync_batch_session_revision") == max(row.Revision, 1), nil
	}
	if r.NotesWritten || !r.ManualEndRequested && r.Intent == nil {
		return nil, false, nil
	}
	for _, part := range parts {
		c.silent = c.silent && !part.HasResult
	}
	c.wholeSpeech = !c.silent && len(parts) == 1
	next := maps.Clone(m)
	if !c.silent && (r.ProjectionRevision == 0 || !truthy(m["has_content"])) {
		return nil, false, nil
	}
	if c.silent {
		c.silent = repairSilentProjection(next, parts, r.ProjectionRevision)
	}
	err := c.apply(next, row.ConversationID, w.Clock.Now(), func(id string) (session.FinishWindow, error) {
		window, err := read.document("conversations/" + id)
		return finishWindow(window), err
	})
	if err != nil || next["v3_manual_end"] != true {
		return nil, false, err
	}
	return finishPatch(m, next, max(row.Revision, 1)), true, nil
}

func finishPatch(m, next rules.AssignmentRow, revision int64) map[string]any {
	fields := map[string]any{"sync_batch_session_revision": revision}
	for _, key := range []string{"v3_manual_end", "v3_pending", "v3_pending_since", "v3_native_manual_ready_revision", "v3_native_manual_ready_proof", "v3_manual_finish_empty", "record_projection_revision", "record_transcription_empty"} {
		if v, ok := next[key]; ok && !wireValuesEqual(m[key], v) {
			fields[key] = wireValue(v)
		}
	}
	if fields["v3_manual_end"] == true {
		clearUnavailable(m, fields)
	}
	return fields
}

func repairable(r session.RecordRow, revision int64, id string) bool {
	return revision > 0 && r.UploadRevision.Is(revision) && r.ID == id && r.LaneOwner == session.RecordLaneOwner &&
		r.Recording && r.Status == "completed" && r.AudioClosed && !r.UploadSessions && !r.UploadFailed && !r.AudioPartial &&
		!r.Deleted && !r.Discarded && !r.Locked && !r.Retained && r.MergedInto == "" && r.ProtectionLevel != "private" && r.PrivateCloudSync
}

// A silent batch can complete a recording with live words. Only a genuinely
// empty card gets empty spans. Preserve an existing projection of live words.
func repairSilentProjection(next rules.AssignmentRow, parts []session.FinishPart, revision int64) bool {
	empty := !truthy(next["has_content"]) && !truthy(next["transcript_segments"])
	if empty || revision == 0 {
		next["record_projection_revision"] = revision + 1
	}
	if empty {
		for _, part := range parts {
			rules.StampSilentRecord(next, part.Start, part.End)
		}
	}
	return empty
}
