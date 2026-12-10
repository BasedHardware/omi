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

// recordPartSeconds is the assignment part length the record oracle splits
// a unit into (TestRecordReplacementPythonParity).
const recordPartSeconds = 300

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
	binding := RecordBinding{TargetID: row.ConversationID, SegmentIDs: keys, Native: true}
	for _, c := range chunks {
		requests, err := w.recordRequests(row, binding, c)
		if err != nil {
			return err
		}
		for _, request := range requests {
			_, err = w.ReplaceRecord(ctx, a, request)
			if errors.Is(err, rules.AssignmentError("record_target_missing")) {
				return session.ErrDeleted
			}
			if err != nil {
				return err
			}
		}
	}
	return nil
}

// recordRequests builds the replacement of one chunk: one request per
// assignment part, or one terminal-empty request when no word survived.
func (w RecordWriter) recordRequests(row session.Session, binding RecordBinding, c session.Chunk) ([]RecordRequest, error) {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return nil, session.ErrInvalid
	}
	media, err := decodeSpeech(c, meta, row.ConversationID)
	if err != nil {
		return nil, err
	}
	media.BatchSegmentID, media.TimingStore = media.SegmentID, "batch"
	unit := RecordUnit{CaptureAt: c.CaptureStart, Duration: c.CaptureEnd - c.CaptureStart}
	request := func(incoming rules.AssignmentRow) RecordRequest {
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
		return []RecordRequest{request(RecordSilenceIncoming(binding, unit, row.Protection))}, nil
	}
	parts, err := rules.SplitAssignmentMedia(media, recordPartSeconds, urlUUID)
	if err != nil {
		return nil, err
	}
	out := make([]RecordRequest, 0, len(parts))
	for _, part := range parts {
		incoming, err := rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{
			Media: part, RecordOrigin: true, AuthoritativeLabels: true, VendorTurns: true, UUIDv5URL: urlUUID,
			Binding: rules.ProjectionBinding{Source: meta.Source, ClientDeviceID: meta.ClientDeviceID,
				Language: meta.Language, DataProtectionLevel: row.Protection},
		})
		if err != nil {
			return nil, err
		}
		out = append(out, request(incoming))
	}
	return out, nil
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
		if !found || truthy(stored["deleted"]) {
			return session.ErrDeleted
		}
		out = session.Conversation{ID: target, Live: true, Protection: value[string](stored, "data_protection_level")}
		return nil
	})
	return out, err
}
