package batchconv

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	unavailable         = "v3_transcript_unavailable"
	unavailableRevision = "v3_transcript_unavailable_revision"
	finishCheck         = "v3_finish_copy_check"
)

// A negative transcription result is not evidence of silence. Scope the
// placeholder to this seal. A new revision or real text can replace it.
func markedUnavailable(m rules.AssignmentRow) bool {
	rev, ok := session.IntOf(m[unavailableRevision]).Positive()
	return ok && m[unavailable] == true && session.IntOf(m["record_upload_revision"]).Is(rev)
}

func unavailableSource(row session.Session, m rules.AssignmentRow) bool {
	r := finishSource(m)
	if !repairable(r, completion(row).revision, row.ConversationID) || m[sessionBinding] != nil ||
		value[int64](m, "sync_batch_session_revision") > max(row.Revision, 1) ||
		truthy(m["has_content"]) || truthy(m[transcriptField]) || (!r.ManualEndRequested && r.Intent == nil) || r.ManualEnd || r.CustomSTT || (r.ProtectionLevel != "standard" && r.ProtectionLevel != "enhanced") || r.FinishedAt.IsZero() ||
		r.SealedAt <= 0 || math.IsNaN(r.SealedAt) || r.SealedAt >= 1e11 ||
		truthy(m["sync_merged_from"]) || truthy(m["deleted_spans"]) || truthy(m["sync_processing_hold"]) ||
		m["v3_native_manual_ready_revision"] != nil || truthy(m["v3_notes_written"]) || truthy(m["v3_manual_finish_empty"]) || truthy(m["record_transcription_empty"]) {
		return false
	}
	if r.Intent == nil {
		return r.ManualEndRequested && row.Finish == nil
	}
	f := row.Finish
	return f != nil && f.Valid() && f.UploadRevision == completion(row).revision && f.SealedAt == r.SealedAt &&
		f.Revision > 0 && r.Intent.Revision.Is(f.Revision) && r.FinalizationRevision.Is(f.Revision) &&
		f.JobID == r.Intent.JobID && f.JobID == r.FinalizationJobID && r.Intent.FinishedAt.Equal(r.FinishedAt)
}

// CheckUnavailable reserves a bounded metadata check, or publishes its result
// after the worker has verified every copy. Both passes re-read the source and
// the hold authorities. The reservation survives worker replacement and a lost
// response. The transaction never stamps a silent span, note or upload receipt.
func (w RecordWriter) CheckUnavailable(ctx context.Context, a queue.Admitting, row session.Session, now time.Time, attempt int64) (int64, error) {
	var result int64
	if err := a.Err(); err != nil {
		return 0, err
	}
	if row.UID != a.Tenant() {
		return 0, docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("users", row.UID, "conversations", row.ConversationID)
	if err != nil {
		return 0, err
	}
	err = w.tx(ctx, a, "record", func(tx *docstore.Tx) error {
		result = 0
		m, readErr := w.noticeSource(tx, row)
		if readErr != nil || m == nil {
			return readErr
		}
		var update map[string]any
		result, update = unavailableUpdate(row, m, now, attempt)
		if update == nil {
			return nil
		}
		w.count("record", "write", 1)
		return tx.Update(ref, update)
	})
	return result, err
}

func unavailableUpdate(row session.Session, m rules.AssignmentRow, now time.Time, attempt int64) (int64, map[string]any) {
	var result int64
	if !unavailableSource(row, m) || markedUnavailable(m) {
		return 0, nil
	}
	rev := completion(row).revision
	seal := finishSource(m).SealedAt
	check := value[map[string]any](m, finishCheck)
	same := session.IntOf(check["revision"]).Is(rev) && session.FloatOf(check["sealed_at"]) == seal
	if attempt > 0 && !same {
		return 0, nil
	}
	if !same {
		check = nil
	}
	count := value[int64](check, "attempts")
	if count < 0 || count == math.MaxInt64 || (attempt == 0 && count >= session.InitialFinishChecks && now.Before(value[time.Time](check, "retry_at"))) {
		return 0, nil
	}
	observed, request := finishTimes(m, check, now)
	switch {
	case request.IsZero() || request.After(now.Add(-24*time.Hour)):
		if attempt != 0 || check != nil || !request.IsZero() {
			return 0, nil
		}
	case attempt == 0:
		count++
		result = count
	default:
		if count != attempt || !value[time.Time](check, "requested_at").Equal(request) || !session.IntOf(check["content_revision"]).Is(value[int64](m, "sync_content_revision")) {
			return 0, nil
		}
		pending := value[time.Time](m, "v3_pending_since")
		if pending.IsZero() || pending.After(now) {
			pending = now
		}
		result = attempt

		return result, map[string]any{unavailable: true, unavailableRevision: rev, "v3_pending": true, "v3_pending_since": pending, finishCheck: docstore.DeleteField}
	}

	return result, map[string]any{finishCheck: map[string]any{
		"revision": rev, "sealed_at": seal, "observed_at": observed, "requested_at": request, "content_revision": value[int64](m, "sync_content_revision"), "attempts": count,
		// Keep the attempt monotonic so a late worker cannot confirm a newer reservation.
		"retry_at": now.Add(time.Hour),
	}}
}

func finishTimes(m rules.AssignmentRow, check map[string]any, now time.Time) (time.Time, time.Time) {
	observed := value[time.Time](check, "observed_at")
	request := value[time.Time](value[map[string]any](m, "v3_finish_requested"), "at")
	// Not every legacy request has a timestamp. In that case wait a full
	// day from the first eligible observation, even across restarts.
	if request.IsZero() {
		request = observed
	}
	if observed.IsZero() {
		observed = now
	}
	return observed, request
}

func (w RecordWriter) noticeSource(tx *docstore.Tx, row session.Session) (rules.AssignmentRow, error) {
	target := row.ConversationID
	read := w.newRecordReader(tx, "record", row.UID, map[string]map[string]any{}, nil, RecordBinding{Native: true, TargetID: target})
	deleted, err := read.document("deleted_conversations/" + target)
	if err != nil || deleted != nil {
		return nil, err
	}
	m, err := read.document("conversations/" + target)
	if err != nil || m == nil || isPrePairingQuarantined(m) || truthy(m[quarantineHoldField]) {
		return nil, err
	}
	ref, err := docstore.Doc("legal_holds", row.UID)
	if err != nil {
		return nil, err
	}
	var hold map[string]any
	if _, err = w.read(tx, "record", ref, &hold); err != nil || !(docstore.DeletionState{Hold: hold}).HoldClear() {
		return nil, err
	}
	return m, nil
}

// A new upload can supersede an older notice before the transcript or
// definitive Finish arrives. Neither marker belongs on the resolved source.
func clearUnavailable(stored, fields map[string]any) bool {
	_, flag := stored[unavailable]
	_, revision := stored[unavailableRevision]
	if !flag && !revision {
		return false
	}
	fields[unavailable] = docstore.DeleteField
	fields[unavailableRevision] = docstore.DeleteField
	return true
}
