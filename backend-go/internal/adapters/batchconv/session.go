package batchconv

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	sessionBinding = "sync_batch_session_id"
	// Mirrors ENRICHMENT_MAX_AGE_HOURS in backend/config/enrichment.py.
	summaryRepairWindow = 72 * time.Hour
)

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
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return session.ErrDeleted
	}
	return err
}

// Account deletion can be cancelled. Keep external publication retryable
// until a conversation deletion or the account purge settles it.
func (s SessionWriter) publicationTx(ctx context.Context, a queue.Admitting, kind session.Kind, path string, fn func(*docstore.Tx) error) error {
	if normalized, _ := kind.Normalize(); normalized != session.ExternalUpload {
		return s.tx(ctx, a, path, fn)
	}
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
	attempts := 0
	version, err := s.txVersion(ctx, a, path, func(tx *docstore.Tx) error {
		attempts++
		target = session.Conversation{}
		if fenceErr := s.journal(tx, row, path); fenceErr != nil {
			return fenceErr
		}
		live, fields, lookupErr := s.findSessionLive(tx, user, row)
		if lookupErr != nil {
			return lookupErr
		}
		if live != "" && !outsideNative(fields, row) {
			ref, refErr := docstore.Doc("users", row.UID, "conversations", live)
			if refErr != nil {
				return refErr
			}
			if bindErr := s.bindDevice(tx, row, live); bindErr != nil {
				return bindErr
			}
			target = session.Conversation{ID: live, Live: true, Protection: value[string](fields, "data_protection_level")}
			s.count(path, "write", 1)
			return tx.Update(ref, map[string]any{sessionBinding: row.ID})
		}
		return s.createSessionPlaceholder(tx, path, user, row, fields, &target)
	})
	target.Version = version
	return target, initializationError(row.Kind, attempts, err)
}

// A later callback refusing the write says nothing about an earlier
// commit attempt. Leave the SQL marker set for binding recovery.
func initializationError(kind session.Kind, attempts int, err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		if normalized, _ := kind.Normalize(); normalized != session.ExternalUpload {
			return session.ErrDeleted
		}
		// The fence runs before the callback. A prior callback may have committed.
		if attempts == 0 {
			return errors.Join(err, session.ErrInitializeRefused)
		}
	}
	if attempts != 1 && errors.Is(err, session.ErrInitializeRefused) {
		return session.ErrMissingBinding
	}
	return err
}

func (s SessionWriter) createSessionPlaceholder(tx *docstore.Tx, path string, user docstore.Ref, row session.Session, original map[string]any, target *session.Conversation) error {
	var policy map[string]any
	found, lookupErr := s.read(tx, path, user, &policy)
	if lookupErr != nil {
		return lookupErr
	}
	if !found {
		return session.ErrInitializeRefused
	}
	level := value[string](policy, "data_protection_level")
	if level == "" {
		level = "enhanced"
	}
	cloudSync, configured := policy["private_cloud_sync_enabled"]
	if (original["data_protection_level"] == "enhanced" && level != "enhanced") || (level != "standard" && level != "enhanced") || policy["migration_status"] != nil ||
		(configured && cloudSync != true) {
		return errors.Join(ErrPrivacy, session.ErrInitializeRefused)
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
		"transcript_segments": []any{}, "is_locked": row.Metadata.Locked || truthy(original["is_locked"]),
		"client_device_id": row.Metadata.ClientDeviceID, "language": row.Metadata.Language,
		"client_platform": nil, "geolocation": nil,
	}
	if row.Metadata.ClientPlatform != "" {
		fields["client_platform"] = row.Metadata.ClientPlatform
	}
	if at := row.Metadata.Geolocation; at != nil {
		fields["geolocation"] = geolocationFields(at)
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
		return s.namedSessionLive(tx, row, id)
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
			"record_lane_owner", "record_audio_closed", "is_locked", "data_protection_level", sessionBinding}}
	matches, err := s.scan(tx, path, user, overlap)
	if err != nil || len(matches) != 1 || !liveOverlap(matches[0].Fields, row) {
		return "", nil, err
	}
	return relativeConversation(matches[0].Path), matches[0].Fields, nil
}

func (s SessionWriter) namedSessionLive(tx *docstore.Tx, row session.Session, id string) (string, map[string]any, error) {
	const path = "initialize"
	ref, err := docstore.Doc("users", row.UID, "conversations", id)
	if err != nil {
		return "", nil, err
	}
	var current map[string]any
	found, err := s.read(tx, path, ref, &current)
	if err != nil {
		return "", nil, err
	}
	if kind, _ := row.Kind.Normalize(); kind == session.ExternalUpload {
		if tombErr := s.checkTombstone(tx, path, row.UID, id, id); tombErr != nil {
			return "", nil, tombErr
		}
	}
	if !found {
		return "", nil, session.ErrInitializeRefused
	}
	if current["deleted"] == true {
		return "", nil, session.InitializationDeletionError{ID: id}
	}
	if truthy(current["deleted"]) {
		return "", nil, session.ErrInitializeRefused
	}
	if liveOverlap(current, row) {
		return id, current, nil
	}
	return "", nil, nil
}

func outsideNative(doc map[string]any, row session.Session) bool {
	kind, _ := row.Kind.Normalize()
	return kind == session.ExternalUpload && truthy(doc["record_audio_closed"]) &&
		!rules.BatchTargetContains(doc, rules.AssignmentRow{
			"started_at": partTime(row.CaptureStart), "finished_at": partTime(row.CaptureEnd),
		})
}

func liveOverlap(doc map[string]any, row session.Session) bool {
	if truthy(doc["deleted"]) || truthy(doc["uses_custom_stt"]) || truthy(doc[sessionBinding]) {
		return false
	}
	from, to := partTime(row.CaptureStart), partTime(row.CaptureEnd)
	start, finish := value[time.Time](doc, "started_at"), value[time.Time](doc, "finished_at")
	return !start.IsZero() && !start.After(to) && (finish.IsZero() || !finish.Before(from))
}

func relativeConversation(path string) string {
	_, id, _ := strings.Cut(path, "/conversations/")
	return id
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
	err = s.publicationTx(ctx, a, row.Kind, "flush", func(tx *docstore.Tx) error {
		if fenceErr := s.journal(tx, row, "flush"); fenceErr != nil {
			return fenceErr
		}
		clear(added)
		stored, readErr := s.readBoundSession(tx, ref, row.ID)
		if readErr != nil {
			return readErr
		}
		if cleanupErr := s.retireDeviceBinding(tx, "flush", row); cleanupErr != nil {
			return cleanupErr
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

func (s SessionWriter) readBoundSession(tx *docstore.Tx, ref docstore.Ref, id string) (map[string]any, error) {
	var stored map[string]any
	found, err := s.read(tx, "flush", ref, &stored)
	if err != nil {
		return nil, err
	}
	if !found || truthy(stored["deleted"]) || value[string](stored, sessionBinding) != id {
		return nil, session.ErrDeleted
	}
	return stored, nil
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
		"data_protection_level": row.Protection, "started_at": partTime(row.CaptureStart), "status": "processing",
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
	completeFirstText(fields, row, stored, s.Clock.Now())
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

// completeFirstText moves this session's own placeholder to completed with its
// first text, as Python's projection does. Left processing, Python's crash sweep
// closes it as abandoned.
func completeFirstText(fields map[string]any, row session.Session, stored map[string]any, now time.Time) {
	if fields["has_content"] != true || row.Live || row.ConversationID != row.ID || !openPlaceholder(stored) {
		return
	}
	fields["status"] = "completed"
	if summaryWaived(stored) || truthy(stored["user_title"]) || truthy(stored["user_overview"]) {
		return
	}
	// Home shows a completed row without notes only while a summary is owed.
	// The session outbox owns that summary, so the debt falls due after the
	// repair sweep's 72-hour window: a second summary cannot start mid-upload.
	pending := float64(now.UnixMicro()) / 1e6
	fields["summary_first_pending_at"], fields["summary_due_at"] = pending, pending+summaryRepairWindow.Seconds()
}

// openPlaceholder recognizes a generated row still waiting for its first text,
// including one that Python's crash sweep closed while its audio waited.
func openPlaceholder(row map[string]any) bool {
	if truthy(row["has_content"]) {
		return false
	}
	decision := asMap(row["relevance_decision"])
	swept := row["status"] == "completed" && decision["trigger"] == "orphan_terminal" && decision["decided_by"] == "policy"
	return row["status"] == "processing" || swept
}

func userEdited(row map[string]any) bool {
	for _, key := range []string{"has_transcript_corrections", "user_title", "user_overview", "starred", "folder_user_set", "sync_relevance_user_kept", "has_photos"} {
		if truthy(row[key]) {
			return true
		}
	}
	return false
}

func geolocationFields(at *session.Geolocation) map[string]any {
	return map[string]any{
		"google_place_id": optional(at.GooglePlaceID), "latitude": at.Latitude, "longitude": at.Longitude,
		"address": optional(at.Address), "location_type": optional(at.LocationType),
		"captured_at": optional(at.CapturedAt), "capture_source": optional(at.CaptureSource),
		"accuracy": optional(at.Accuracy), "altitude": optional(at.Altitude),
	}
}

func optional[T any](v *T) any {
	if v == nil {
		return nil
	}
	return *v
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
