package batchconv

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// RecordWriter publishes a session by its kind. A native recording replaces
// the provisional text of the recording conversation it names, one unit per
// chunk, through ReplaceRecord. Every other kind uses the session writer
// unchanged.
type RecordWriter struct {
	SessionWriter
	// StoredBytes estimates the protected stored size of a planned write. Nil
	// leaves size rollover to the known-full list, as on the session path.
	StoredBytes func(path string, current rules.AssignmentRow, write rules.AssignmentWrite) int
}

var _ session.ConversationWriter = RecordWriter{}

// Initialize binds a native recording to its recording conversation without
// writing to it. Other kinds bind or create a placeholder as before.
func (w RecordWriter) Initialize(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	if row.Kind != session.NativeRecord {
		return w.SessionWriter.Initialize(ctx, a, row)
	}
	return w.bindRecord(ctx, a, row)
}

// Recover rereads the recording conversation; binding it never wrote anything.
func (w RecordWriter) Recover(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	if row.Kind != session.NativeRecord {
		return w.SessionWriter.Recover(ctx, a, row)
	}
	return w.bindRecord(ctx, a, row)
}

// DiscardEmpty leaves a recording conversation in place: it belongs to the
// recording, not to the session that found no words in it.
func (w RecordWriter) DiscardEmpty(ctx context.Context, a queue.Admitting, row session.Session) error {
	if row.Kind != session.NativeRecord {
		return w.SessionWriter.DiscardEmpty(ctx, a, row)
	}
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != row.UID {
		return docstore.ErrOwnerMismatch
	}
	return nil
}

// Flush replaces each settled chunk's span of the recording conversation.
// Each unit is one ReplaceRecord transaction; a unit that needs a rollover
// writes nothing and returns ErrRecordRollover, so the caller does not mark
// the revision published. Units before it are complete, idempotent
// replacements that a retry or a handoff applies again unchanged.
func (w RecordWriter) Flush(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) error {
	if row.Kind != session.NativeRecord {
		return w.SessionWriter.Flush(ctx, a, row, chunks)
	}
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != row.UID {
		return docstore.ErrOwnerMismatch
	}
	keys := make([]string, len(chunks))
	for i, c := range chunks {
		if c.UID != row.UID || c.SessionID != row.ID || c.State != session.Complete || c.Kind != session.NativeRecord {
			return session.ErrInvalid
		}
		keys[i] = string(c.Key)
	}
	if row.Metadata.CoverRelease {
		if err := w.markCoverRelease(ctx, a, row); err != nil {
			return err
		}
	}
	binding := RecordBinding{TargetID: row.ConversationID, SegmentIDs: keys, Native: true}
	for _, c := range chunks {
		request, err := w.recordRequest(row, binding, c)
		if err != nil {
			return err
		}
		_, err = w.ReplaceRecord(ctx, a, request)
		if isTerminalRecordError(err) {
			return session.ErrDeleted
		}
		if err != nil {
			return err
		}
	}
	return nil
}

// markCoverRelease marks the recording before its first released words appear.
func (w RecordWriter) markCoverRelease(ctx context.Context, a queue.Admitting, row session.Session) error {
	ref, err := docstore.Doc("users", row.UID, "conversations", row.ConversationID)
	if err != nil {
		return err
	}
	const path = "record_cover_release"
	return w.tx(ctx, a, path, func(tx *docstore.Tx) error {
		var stored map[string]any
		found, readErr := w.read(tx, path, ref, &stored)
		if readErr != nil {
			return readErr
		}
		if !found || truthy(stored["deleted"]) {
			return session.ErrDeleted
		}
		if truthy(stored[coverReleased]) {
			return nil
		}
		w.count(path, "write", 1)
		return tx.Update(ref, map[string]any{coverReleased: true})
	})
}

// isTerminalRecordError reports target lifecycle refusals that cannot succeed
// on retry (missing, soft-deleted/merged, or moved off the batch record lane).
func isTerminalRecordError(err error) bool {
	return errors.Is(err, rules.AssignmentError("record_target_missing")) ||
		errors.Is(err, rules.AssignmentError("record_target_retired")) ||
		errors.Is(err, rules.AssignmentError("record_route_owner_changed"))
}

// recordRequest builds the single replacement request for one chunk, matching
// Python projection.py:1090 (record-origin units are never split into parts,
// so the whole chunk span replaces provisional text in one atomic transaction).
func (w RecordWriter) recordRequest(row session.Session, binding RecordBinding, c session.Chunk) (RecordRequest, error) {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return RecordRequest{}, session.ErrInvalid
	}
	media, err := decodeSpeech(c, meta, row.ConversationID)
	if err != nil {
		return RecordRequest{}, err
	}
	media.BatchSegmentID, media.TimingStore = media.SegmentID, "batch"
	unit := RecordUnit{CaptureAt: c.CaptureStart, Duration: c.CaptureEnd - c.CaptureStart}
	build := func(incoming rules.AssignmentRow) RecordRequest {
		now := w.Clock.Now()
		return RecordRequest{Plan: RecordPlanInput{
			OwnerID: row.UID, Binding: binding, Span: RecordSpan(binding, unit), Incoming: incoming,
			Now: now, ArrivalAt: c.ReceivedAt, StoredBytes: w.StoredBytes,
			// The assignment policy of a native recording's batch unit.
			Policy: rules.AssignmentPolicy{RecordedTime: true, VendorTurns: true, ManualEndMarker: true},
		}}
	}
	if len(media.Words) == 0 {
		unit.TerminalEmptyOutcome = "no_recoverable_speech"
		return build(RecordSilenceIncoming(binding, unit, row.Protection)), nil
	}
	incoming, err := rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{
		Media: media, RecordOrigin: true, AuthoritativeLabels: true, VendorTurns: true, UUIDv5URL: urlUUID,
		Binding: rules.ProjectionBinding{Source: meta.Source, ClientDeviceID: meta.ClientDeviceID,
			Language: meta.Language, DataProtectionLevel: row.Protection},
	})
	if err != nil {
		return RecordRequest{}, err
	}
	return build(incoming), nil
}

// bindRecord reads the recording conversation the admission named. A missing
// or deleted recording ends the session.
func (w RecordWriter) bindRecord(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	if err := a.Err(); err != nil {
		return session.Conversation{}, err
	}
	if a.Tenant() != row.UID {
		return session.Conversation{}, docstore.ErrOwnerMismatch
	}
	target := row.Metadata.ConversationID
	if target == "" || row.Metadata.UntrustedCapture {
		return session.Conversation{}, session.ErrInvalid
	}
	ref, err := docstore.Doc("users", row.UID, "conversations", target)
	if err != nil {
		return session.Conversation{}, err
	}
	const path = "record_initialize"
	var out session.Conversation
	err = w.tx(ctx, a, path, func(tx *docstore.Tx) error {
		var stored map[string]any
		found, readErr := w.read(tx, path, ref, &stored)
		if readErr != nil {
			return readErr
		}
		if session.RetainedCapture(stored) {
			return session.ErrRetained
		}
		if !found || truthy(stored["deleted"]) {
			return session.ErrDeleted
		}
		out = session.Conversation{ID: target, Live: true, Protection: value[string](stored, "data_protection_level")}
		return nil
	})
	return out, err
}
