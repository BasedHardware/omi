package batchconv

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const sessionBinding = "sync_batch_session_id"

// SessionWriter publishes session conversations with document and privacy fences.
type SessionWriter struct {
	CheckJournal       func(*docstore.Tx, string, int64) error
	Docs               *docstore.Store
	Codec              crypt.Codec
	Clock              clock.Clock
	Count              func(path, operation string, n int)
	ObserveAmbientText func(seconds float64)
}

var _ session.ConversationWriter = SessionWriter{}

func (s SessionWriter) count(path, operation string, n int) {
	if s.Count != nil {
		s.Count(path, operation, n)
	}
}

type sessionTransaction interface {
	SessionTransaction(context.Context, docstore.Live, string, func(*docstore.Tx) error) (time.Time, error)
}

type sessionUpdater interface {
	SessionUpdateExisting(context.Context, docstore.Live, string, string, time.Time, map[string]any) error
}

func (s SessionWriter) tx(ctx context.Context, a queue.Admitting, path string, fn func(*docstore.Tx) error) error {
	_, err := s.txVersion(ctx, a, path, fn)
	return err
}

func (s SessionWriter) txVersion(ctx context.Context, a queue.Admitting, path string, fn func(*docstore.Tx) error) (time.Time, error) {
	if tx, ok := any(s.Docs).(sessionTransaction); ok {
		return tx.SessionTransaction(ctx, a, a.Tenant(), fn)
	}
	// The existing platform can run the same publication safely. Account for
	// its additional deletion-marker read, including rejected attempts.
	attempts := 0
	err := s.Docs.Fenced(ctx, a, a.Tenant(), func(tx *docstore.Tx) error {
		attempts++
		s.count(path, "read", 1)
		return fn(tx)
	})
	if attempts == 0 {
		s.count(path, "read", 1)
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return time.Time{}, session.ErrDeleted
	}
	return time.Time{}, err
}

func (s SessionWriter) read(tx *docstore.Tx, path string, ref docstore.Ref, dst *map[string]any) (bool, error) {
	s.count(path, "read", 1)
	return tx.Get(ref, dst)
}

func (s SessionWriter) scan(tx *docstore.Tx, path string, user docstore.Ref, query docstore.GroupScan) ([]docstore.ScanRow, error) {
	rows, err := tx.ScanChildren(user, query)
	s.count(path, "read", max(1, len(rows)))
	return rows, err
}

// Initialize binds a live conversation or creates a processing placeholder.
func (s SessionWriter) Initialize(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	if err := a.Err(); err != nil {
		return session.Conversation{}, err
	}
	if a.Tenant() != row.UID {
		return session.Conversation{}, docstore.ErrOwnerMismatch
	}
	user, err := docstore.Doc("users", row.UID)
	if err != nil {
		return session.Conversation{}, err
	}
	var target session.Conversation
	const path = "initialize"
	version, err := s.txVersion(ctx, a, path, func(tx *docstore.Tx) error {
		if fenceErr := s.journal(tx, row, path); fenceErr != nil {
			return fenceErr
		}
		live, fields, lookupErr := s.findSessionLive(tx, user, row)
		if lookupErr != nil {
			return lookupErr
		}
		if live != "" {
			ref, refErr := docstore.Doc("users", row.UID, "conversations", live)
			if refErr != nil {
				return refErr
			}
			target = session.Conversation{ID: live, Live: true, Protection: value[string](fields, "data_protection_level")}
			s.count(path, "write", 1)
			return tx.Update(ref, map[string]any{sessionBinding: row.ID})
		}
		return s.createSessionPlaceholder(tx, path, user, row, &target)
	})
	target.Version = version
	return target, err
}

func (s SessionWriter) createSessionPlaceholder(tx *docstore.Tx, path string, user docstore.Ref, row session.Session, target *session.Conversation) error {
	var policy map[string]any
	found, lookupErr := s.read(tx, path, user, &policy)
	if lookupErr != nil {
		return lookupErr
	}
	if !found {
		return session.ErrDeleted
	}
	level := value[string](policy, "data_protection_level")
	if level == "" {
		level = "enhanced"
	}
	cloudSync, configured := policy["private_cloud_sync_enabled"]
	if (level != "standard" && level != "enhanced") || policy["migration_status"] != nil ||
		(configured && cloudSync != true) {
		return ErrPrivacy
	}
	ref, refErr := docstore.Doc("users", row.UID, "conversations", row.ID)
	if refErr != nil {
		return refErr
	}
	*target = session.Conversation{ID: row.ID, Protection: level}
	fields := map[string]any{
		"structured":     rules.SessionPlaceholderStructured(partTime(row.CaptureStart)),
		"summary_due_at": nil, "summary_first_pending_at": nil,
		"id": row.ID, "uid": row.UID, sessionBinding: row.ID, "status": "processing",
		"source": row.Metadata.Source, "created_at": partTime(row.CaptureStart), "started_at": partTime(row.CaptureStart),
		"finished_at": partTime(row.CaptureEnd), "sync_recorded_end_at": partTime(row.CaptureEnd), "data_protection_level": level,
		"recording": false, "deleted": false, "discarded": false, "has_content": false,
		"home_list_visible": true, "home_sort_at": partTime(row.CaptureStart),
		"transcript_segments": []any{}, "is_locked": row.Metadata.Locked,
		"client_device_id": row.Metadata.ClientDeviceID, "language": row.Metadata.Language,
	}
	if row.Metadata.UntrustedCapture {
		fields["capture_time_trust"] = "untrusted"
		if shouldQuarantineUntrustedCapture(row, policy) {
			stampQuarantineFields(fields, nil, policy, s.Clock.Now())
		}
	}
	if row.Metadata.Source == "" {
		fields["source"] = "omi"
	}
	reader := encoder{codec: s.Codec, owner: row.UID, now: s.Clock.Now(), summaryLane: "batch"}
	if _, err := reader.protect(fields, nil); err != nil {
		return err
	}
	s.count(path, "write", 1)
	return tx.Create(ref, fields)
}

func (s SessionWriter) findSessionLive(tx *docstore.Tx, user docstore.Ref, row session.Session) (string, map[string]any, error) {
	const path = "initialize"
	if row.Metadata.UntrustedCapture {
		return "", nil, nil
	}
	if id := row.Metadata.ConversationID; id != "" {
		ref, err := docstore.Doc("users", row.UID, "conversations", id)
		if err != nil {
			return "", nil, err
		}
		var current map[string]any
		found, err := s.read(tx, path, ref, &current)
		if err != nil {
			return "", nil, err
		}
		if !found || truthy(current["deleted"]) {
			return "", nil, session.ErrDeleted
		}
		if liveOverlap(current, row) {
			return id, current, nil
		}
		return "", nil, nil
	}
	// Without a target, time overlap alone cannot identify the recording device.
	if row.Metadata.ClientDeviceID == "" {
		return "", nil, nil
	}
	overlap := docstore.GroupScan{Collection: "conversations", Limit: 1,
		Filters: []docstore.Filter{
			{Field: "recording", Operator: "==", Value: true},
			{Field: "client_device_id", Operator: "==", Value: row.Metadata.ClientDeviceID},
			{Field: "started_at", Operator: "<=", Value: partTime(row.CaptureEnd)},
		},
		Orders: []docstore.ScanOrder{{Field: "started_at", Descending: true}},
		Fields: []string{"started_at", "finished_at", "recording", "deleted", "uses_custom_stt",
			"data_protection_level", sessionBinding}}
	matches, err := s.scan(tx, path, user, overlap)
	if err != nil || len(matches) != 1 || !liveOverlap(matches[0].Fields, row) {
		return "", nil, err
	}
	return relativeConversation(matches[0].Path), matches[0].Fields, nil
}

func liveOverlap(doc map[string]any, row session.Session) bool {
	if truthy(doc["deleted"]) || truthy(doc["uses_custom_stt"]) || truthy(doc[sessionBinding]) {
		return false
	}
	start, finish := value[time.Time](doc, "started_at"), value[time.Time](doc, "finished_at")
	return !start.IsZero() && !start.After(partTime(row.CaptureEnd)) &&
		(finish.IsZero() || !finish.Before(partTime(row.CaptureStart)))
}

func relativeConversation(path string) string {
	_, id, _ := strings.Cut(path, "/conversations/")
	return id
}

// Recover only rebinds a witnessed row after an ambiguous initialization. An
// absent row may have been deleted after a successful create, so it is final.
func (s SessionWriter) Recover(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	if err := a.Err(); err != nil {
		return session.Conversation{}, err
	}
	if a.Tenant() != row.UID {
		return session.Conversation{}, docstore.ErrOwnerMismatch
	}
	user, err := docstore.Doc("users", row.UID)
	if err != nil {
		return session.Conversation{}, err
	}
	var target session.Conversation
	err = s.tx(ctx, a, "initialize_recover", func(tx *docstore.Tx) error {
		if fenceErr := s.journal(tx, row, "initialize_recover"); fenceErr != nil {
			return fenceErr
		}
		query := docstore.GroupScan{Collection: "conversations", Limit: 1, Fields: []string{"deleted", "data_protection_level"},
			Filters: []docstore.Filter{{Field: sessionBinding, Operator: "==", Value: row.ID}}}
		rows, queryErr := s.scan(tx, "initialize_recover", user, query)
		if queryErr != nil {
			return queryErr
		}
		if len(rows) != 1 || truthy(rows[0].Fields["deleted"]) {
			return session.ErrDeleted
		}
		id := relativeConversation(rows[0].Path)
		target = session.Conversation{ID: id, Live: id != row.ID, Protection: value[string](rows[0].Fields, "data_protection_level")}
		return nil
	})
	return target, err
}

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
	spans, err := sessionSpans(row, chunks)
	if err != nil {
		return err
	}
	// Keep observations local to the winning write attempt. A replayed
	// revision, an abandoned transaction or a tombstone contributes nothing.
	var added map[string]bool
	if s.ObserveAmbientText != nil && row.Finish == nil && !row.Metadata.UntrustedCapture {
		added = make(map[string]bool)
	}
	if handled, updateErr := s.flushPlaceholder(ctx, a, row, spans, added); handled {
		return s.observeFlush(chunks, added, updateErr)
	}
	err = s.tx(ctx, a, "flush", func(tx *docstore.Tx) error {
		if fenceErr := s.journal(tx, row, "flush"); fenceErr != nil {
			return fenceErr
		}
		clear(added)
		var stored map[string]any
		found, readErr := s.read(tx, "flush", ref, &stored)
		if readErr != nil {
			return readErr
		}
		if !found || truthy(stored["deleted"]) || value[string](stored, sessionBinding) != row.ID {
			return session.ErrDeleted
		}
		if value[int64](stored, "sync_batch_session_revision") >= row.Revision {
			return nil
		}
		fields, readErr := s.sessionFields(row, spans, stored, added)
		if readErr != nil {
			return readErr
		}
		s.count("flush", "write", 1)
		return tx.Update(ref, fields)
	})
	if errors.Is(err, docstore.ErrMissing) {
		return session.ErrDeleted
	}
	return s.observeFlush(chunks, added, err)
}

func (s SessionWriter) observeFlush(chunks []session.Chunk, added map[string]bool, err error) error {
	if err != nil || len(added) == 0 {
		return err
	}
	now := s.Clock.Now()
	for _, c := range chunks {
		if !added["final:batch:"+string(c.Key)] || c.ReceivedAt.IsZero() || now.Before(c.ReceivedAt) {
			continue
		}
		lag := c.ReceivedAt.Sub(partTime(c.CaptureEnd))
		if lag >= 0 && lag <= 15*time.Minute {
			s.ObserveAmbientText(now.Sub(c.ReceivedAt).Seconds())
		}
	}
	return nil
}

func (s SessionWriter) flushPlaceholder(ctx context.Context, a queue.Admitting, row session.Session, spans []rules.SessionSpan, added map[string]bool) (bool, error) {
	update, ok := any(s.Docs).(sessionUpdater)
	if row.Metadata.JournalGeneration != nil || !ok || !row.FirstFlush || row.Live || row.Protection == "" || row.ConversationVersion.IsZero() || row.Metadata.UntrustedCapture {
		return false, nil
	}
	// The processing placeholder has an empty transcript. Publish the first
	// revision without loading it. SQL marks the attempt before calling us
	// so retries read current fields and recover any intervening edits.
	fields, encodeErr := s.sessionFields(row, spans, map[string]any{
		"data_protection_level": row.Protection, "started_at": partTime(row.CaptureStart),
	}, added)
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

func (s SessionWriter) sessionFields(row session.Session, spans []rules.SessionSpan, stored map[string]any, added map[string]bool) (map[string]any, error) {
	logical, err := decode(s.Codec, row.UID, stored)
	if err != nil {
		return nil, err
	}
	clockOrigin := partTime(row.CaptureStart)
	closeAt := partTime(row.CaptureEnd)
	finish := closeAt
	if row.Live {
		clockOrigin = value[time.Time](stored, "started_at")
		if current := value[time.Time](stored, "finished_at"); current.After(finish) {
			finish = current
		}
		// Preserve later recorded evidence on a live target without using its finish as a clock source.
		currentClose := value[time.Time](stored, "sync_recorded_end_at")
		if currentClose.IsZero() {
			currentClose = value[time.Time](stored, "last_speech_at")
		}
		if currentClose.After(closeAt) {
			closeAt = currentClose
		}
	}
	segments := rules.RebuildSession(logical, clockOrigin, spans)
	wireSegments := make([]any, len(segments))
	for i, segment := range segments {
		wireSegments[i] = segment
	}
	if added != nil && !deliberateFinish(stored) {
		previous := value[[]any](logical, transcriptField)
		for _, scope := range speakerScopes(wireSegments) {
			added[scope] = true
		}
		for _, scope := range speakerScopes(previous) {
			delete(added, scope)
		}
	}
	fields := map[string]any{
		"transcript_segments": wireSegments, "started_at": clockOrigin, "finished_at": finish,
		"sync_recorded_end_at": closeAt,
		"has_content":          len(segments) > 0, "sync_batch_session_revision": row.Revision,
		"sync_content_revision":     value[int64](stored, "sync_content_revision") + 1,
		"go_batch_last_accepted_at": row.LastChunkAt,
		"data_protection_level":     value[string](stored, "data_protection_level"),
	}
	if row.Metadata.UntrustedCapture {
		fields["capture_time_trust"] = "untrusted"
	}
	if isPrePairingQuarantined(stored) {
		clear(added)
		stampQuarantineFields(fields, stored, nil, s.Clock.Now())
	}
	r := encoder{codec: s.Codec, owner: row.UID, now: s.Clock.Now(), summaryLane: "batch"}
	remove, err := r.protect(fields, stored)
	if err != nil {
		return nil, err
	}
	for _, field := range remove {
		fields[field] = nil
	}
	return fields, nil
}

func sessionSpans(row session.Session, chunks []session.Chunk) ([]rules.SessionSpan, error) {
	spans := make([]rules.SessionSpan, 0, len(chunks))
	for _, c := range chunks {
		if c.UID != row.UID || c.SessionID != row.ID || c.State != session.Complete {
			return nil, session.ErrInvalid
		}
		var meta session.Metadata
		if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
			return nil, session.ErrInvalid
		}
		media, err := decodeSpeech(c, meta, row.ConversationID)
		if err != nil {
			return nil, err
		}
		incoming, err := rules.BuildAssignmentIncoming(rules.AssignmentBuildInput{
			Media: media, UUIDv5URL: urlUUID, AuthoritativeLabels: true, VendorTurns: true,
			Binding: rules.ProjectionBinding{Source: meta.Source, ClientDeviceID: meta.ClientDeviceID, Language: meta.Language},
		})
		if err != nil {
			return nil, err
		}
		spans = append(spans, rules.SessionSpan{Start: c.CaptureStart, End: c.CaptureEnd, Scope: "final:batch:" + string(c.Key), Incoming: incoming})
	}
	return spans, nil
}

// DiscardEmpty removes only this session's untouched generated placeholder.
// A live row or a user edit survives an empty recognition result.
func (s SessionWriter) DiscardEmpty(ctx context.Context, a queue.Admitting, row session.Session) error {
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
	const path = "discard_empty"
	return s.tx(ctx, a, path, func(tx *docstore.Tx) error {
		var fields map[string]any
		found, err := s.read(tx, path, ref, &fields)
		if err != nil {
			return err
		}
		if !found || truthy(fields["deleted"]) || fields[sessionBinding] != row.ID {
			return session.ErrDeleted
		}
		s.count(path, "write", 1)
		if row.Live || truthy(fields["has_content"]) || truthy(fields["has_transcript_corrections"]) || fields["status"] != "processing" {
			return tx.Update(ref, map[string]any{sessionBinding: nil})
		}
		return tx.Delete(ref)
	})
}

func partTime(seconds float64) time.Time {
	whole, fraction := math.Modf(seconds)
	return time.Unix(int64(whole), int64(math.Round(fraction*1e6))*1e3).UTC()
}

func truthy(raw any) bool {
	switch v := raw.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case map[string]any:
		return len(v) != 0
	case []any:
		return len(v) != 0
	default:
		return true
	}
}
