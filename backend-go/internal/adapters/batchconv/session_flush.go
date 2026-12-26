package batchconv

import (
	"context"
	"errors"
	"slices"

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
	if err := checkReleased(tx, row); err != nil {
		return false, err
	}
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
	if spans, err = s.withoutHomeless(tx, row, logical, spans); err != nil {
		return false, err
	}
	if err = s.retireDeviceBinding(tx, "flush", row); err != nil {
		return false, err
	}
	if value[int64](stored, "sync_batch_session_revision") >= row.Revision {
		return false, nil
	}
	fields, err := s.sessionFields(row, spans, logical, added, parts != nil)
	if err != nil {
		return false, err
	}
	stampReleasedWords(fields, stored, chunks)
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

// withoutHomeless leaves out rescued words of a live recording that no card the owner sees
// would hold: the builder would start a conversation for them. It reads the card in the
// transaction that writes the words. Words an earlier revision wrote stay.
func (s SessionWriter) withoutHomeless(tx *docstore.Tx, row session.Session, stored map[string]any, spans []rules.SessionSpan) ([]rules.SessionSpan, error) {
	if stored["recording"] != true || !slices.ContainsFunc(spans, func(span rules.SessionSpan) bool { return span.Rescued }) {
		return spans, nil
	}
	logical, err := decode(s.Codec, row.UID, stored)
	if err != nil {
		return nil, err
	}
	written := speakerScopes(value[[]any](logical, transcriptField))
	kept := make([]rules.SessionSpan, 0, len(spans))
	for _, span := range spans {
		if span.Rescued && !slices.Contains(written, span.Scope) {
			joins, readErr := s.joinsCard(tx, row.UID, stored, span)
			if readErr != nil {
				return nil, readErr
			}
			if !joins {
				s.count("flush", "rescue_left_out", 1)
				continue
			}
		}
		kept = append(kept, span)
	}
	return kept, nil
}

func (s SessionWriter) joinsCard(tx *docstore.Tx, uid string, recording map[string]any, span rules.SessionSpan) (bool, error) {
	start, end := partTime(span.Start), partTime(span.End)
	id := rules.ClaimedWhole(recording, start, end)
	if id == "" {
		return false, nil
	}
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if err != nil {
		return false, err
	}
	var card map[string]any
	found, err := s.read(tx, "flush", ref, &card)
	return found && rules.TakesRescuedWords(card, start, end, s.Clock.Now()), err
}

func (s SessionWriter) flushPlaceholder(ctx context.Context, a queue.Admitting, row session.Session, spans []rules.SessionSpan, added map[string]bool) (bool, error) {
	update, ok := any(s.Docs).(sessionUpdater)
	if row.Released || row.Metadata.JournalGeneration != nil || !ok || !row.FirstFlush || row.Live || row.Protection == "" || row.ConversationVersion.IsZero() || row.Metadata.UntrustedCapture {
		return false, nil
	}
	// The processing placeholder has an empty transcript. Publish the first
	// revision without loading it. SQL marks the attempt before calling us
	// so retries read current fields and recover any intervening edits.
	fields, encodeErr := s.sessionFields(row, spans, map[string]any{
		"data_protection_level": row.Protection, "started_at": partTime(row.CaptureStart), "status": "processing",
	}, added, false)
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

// Re-read in the transaction that binds a conversation or writes its words.
// A deletion accepted after dispatch can name a different live conversation.
func checkReleased(tx *docstore.Tx, row session.Session) error {
	if !row.Released {
		return nil
	}
	h, err := tx.ReleaseHistory()
	if err != nil {
		return errors.Join(session.ErrReleaseReview, err)
	}
	if h.MayInclude(partTime(row.CaptureStart), partTime(row.CaptureEnd), row.Metadata.UntrustedCapture) {
		return session.ErrReleaseReview
	}
	return nil
}
