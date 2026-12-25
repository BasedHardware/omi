package batchconv

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Flush publishes a session revision while the selected conversation still exists.
func (s SessionWriter) Flush(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) error {
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != row.UID {
		return docstore.ErrOwnerMismatch
	}
	ref, err := docstore.Doc("users", row.UID, "conversations", row.ConversationID)
	if err != nil {
		return err
	}
	spans, err := s.sessionSpans(row, chunks)
	if err != nil {
		return err
	}
	// Keep observations local to the winning write attempt. A replayed
	// revision, an abandoned transaction or a tombstone contributes nothing.
	added := s.newScopes(row)
	if handled, updateErr := s.flushPlaceholder(ctx, a, row, spans, added); handled {
		return s.observeFlush(chunks, added, updateErr)
	}
	v3 := false
	err = s.tx(ctx, a, "flush", func(tx *docstore.Tx) error {
		var txErr error
		v3, txErr = s.flushIn(tx, ref, row, chunks, spans, added)
		return txErr
	})
	if errors.Is(err, docstore.ErrMissing) {
		return session.ErrDeleted
	}
	if err == nil && v3 && s.WakeV3 != nil {
		s.WakeV3(ctx, a, row)
	}
	return s.observeFlush(chunks, added, err)
}

// flushIn is one attempt of the fenced flush transaction. It reports whether the written
// revision waits for v3 processing.
func (s SessionWriter) flushIn(tx *docstore.Tx, ref docstore.Ref, row session.Session, chunks []session.Chunk, spans []rules.SessionSpan, added map[string]bool) (bool, error) {
	if err := s.journal(tx, row, "flush"); err != nil {
		return false, err
	}
	clear(added)
	stored, err := s.readBoundSession(tx, ref, row)
	if err != nil {
		return false, err
	}
	if refusal := refused(tx, row, stored, chunks); refusal != nil {
		return false, refusal
	}
	// Every read precedes the first write: the parts and their retirement marker too.
	logical, parts, err := s.readParts(tx, row.UID, row.ConversationID, stored)
	if err != nil {
		return false, err
	}
	replayed := value[int64](stored, "sync_batch_session_revision") >= row.Revision
	var late *lateSpeech
	if !replayed && s.isLate(row, stored) {
		if late, err = s.readLate(tx, row); err != nil {
			return false, err
		}
	}
	if err = s.retireDeviceBinding(tx, "flush", row); err != nil {
		return false, err
	}
	if replayed {
		return false, nil
	}
	fields, err := s.sessionFields(row, spans, logical, added, parts != nil, late)
	if err != nil {
		return false, err
	}
	stage, err := s.partition(row.UID, row.ConversationID, stored, parts, fields)
	if err != nil {
		return false, err
	}
	s.count("flush", "write", 1)
	if err = tx.Update(ref, fields); err != nil {
		return false, err
	}
	return fields["v3_pending"] == true, stage(tx)
}

func (s SessionWriter) flushPlaceholder(ctx context.Context, a queue.Admitting, row session.Session, spans []rules.SessionSpan, added map[string]bool) (bool, error) {
	update, ok := any(s.Docs).(sessionUpdater)
	if row.Metadata.JournalGeneration != nil || !ok || !row.FirstFlush || row.Live || row.Protection == "" || row.ConversationVersion.IsZero() || row.Metadata.UntrustedCapture ||
		rules.LateSession(nil, partTime(row.CaptureStart), s.Clock.Now()) { // A late row needs the cards around it.
		return false, nil
	}
	// The processing placeholder has an empty transcript. Publish the first
	// revision without loading it. SQL marks the attempt before calling us
	// so retries read current fields and recover any intervening edits.
	fields, encodeErr := s.sessionFields(row, spans, map[string]any{
		"data_protection_level": row.Protection, "started_at": partTime(row.CaptureStart), "status": "processing",
	}, added, false, nil)
	if encodeErr != nil {
		return true, encodeErr
	}
	s.count("flush", "write", 1)
	writeErr := update.SessionUpdateExisting(ctx, a, row.UID, row.ConversationID, row.ConversationVersion, fields)
	if errors.Is(writeErr, docstore.ErrMissing) {
		return true, session.ErrDeleted
	}
	var failure *docstore.CallError
	if !errors.As(writeErr, &failure) || failure.Code != "FailedPrecondition" {
		return true, writeErr
	}
	return false, nil
}
