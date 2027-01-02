package batchconv

import (
	"context"
	"errors"
	"fmt"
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
	sessionBinding  = "sync_batch_session_id"
	sessionRevision = "sync_batch_session_revision"
)

// SessionWriter publishes session conversations with document and privacy fences.
type SessionWriter struct {
	RecordingReads     bool
	Docs               *docstore.Store
	Codec              crypt.Codec
	Clock              clock.Clock
	Count              func(path, operation string, n int)
	ObserveAmbientText func(seconds float64)
	// ObserveCaptureText gets the wait from the end of the sound to its words,
	// and how old the sound was when it arrived. Both are negative or zero for a
	// phone clock ahead of the server's.
	ObserveCaptureText func(wait, late time.Duration)
	// WakeV3 asks for a builder pass after words reach a v3 source. The pending mark is
	// already stored, so a lost wake waits for Python's sweep.
	WakeV3 V3Waker
	// PartsEnabled admits an owner to promoting a transcript into parts. Nil admits nobody.
	// A multipart transcript is always read and, admitted or not, keeps taking new words in
	// parts unless Python's exclusions (lock, backfill lineage, voice links) refuse it.
	PartsEnabled func(owner string) bool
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

// Account deletion can be cancelled, so the owner fence is not a deleted
// conversation for any kind. Keep the work retryable until a conversation
// deletion or the account purge settles it.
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
		if row.Metadata.JournalGeneration != nil {
			return session.ErrInvalid
		}
		if deletionErr := s.checkNeverDeleted(tx, path, row); deletionErr != nil {
			return deletionErr
		}
		live, fields, lookupErr := s.findSessionLive(tx, user, row)
		if lookupErr != nil {
			return lookupErr
		}
		if live != "" && !outsideNative(fields, row) {
			target = session.Conversation{ID: live, Live: true, Protection: value[string](fields, "data_protection_level")}
			return s.bindLive(tx, path, row, live, fields)
		}
		return s.createSessionPlaceholder(tx, path, user, row, fields, &target)
	})
	if !row.Metadata.V3 { // The first flush of a v3 source must read the row.
		target.Version = version
	}
	return target, initializationError(attempts, err)
}

// A later callback refusing the write says nothing about an earlier
// commit attempt. Leave the SQL marker set for binding recovery.
func initializationError(attempts int, err error) error {
	// The fence runs before the callback. A prior callback may have committed.
	if attempts == 0 && errors.Is(err, docstore.ErrOwnerDeleting) {
		return errors.Join(err, session.ErrInitializeRefused)
	}
	if attempts != 1 && errors.Is(err, session.ErrInitializeRefused) {
		return session.ErrMissingBinding
	}
	return err
}

func (s SessionWriter) createSessionPlaceholder(tx *docstore.Tx, path string, user docstore.Ref, row session.Session, original map[string]any, target *session.Conversation) error {
	policy, level, policyErr := s.ownerPolicy(tx, path, user, original)
	if policyErr != nil {
		return policyErr
	}
	ref, refErr := docstore.Doc("users", row.UID, "conversations", row.ID)
	if refErr != nil {
		return refErr
	}
	*target = session.Conversation{ID: row.ID, Protection: level}
	cloudSync, configured := policy["private_cloud_sync_enabled"]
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
		// The account's own setting: off also when it cannot be read, on when it was never set. Without this
		// field Python reads the recording as off and never listens for whose voice it holds.
		"private_cloud_sync_enabled": !configured || cloudSync == true,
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
	if row.Metadata.V3 && !isPrePairingQuarantined(fields) {
		rules.AdmitSessionV3(fields, s.Clock.Now())
	}
	reader := encoder{codec: s.Codec, owner: row.UID, now: s.Clock.Now(), summaryLane: "batch"}
	if _, err := reader.protect(fields, nil); err != nil {
		return err
	}
	s.count(path, "write", 1)
	if s.RecordingReads {
		state := "transcribing"
		if row.AllowanceHeld {
			state = "held"
		}
		stampRecording(fields, state, row.ID)
	}
	return tx.Create(ref, fields)
}

func (s SessionWriter) findSessionLive(tx *docstore.Tx, user docstore.Ref, row session.Session) (string, map[string]any, error) {
	if row.Metadata.UntrustedCapture {
		return "", nil, nil
	}
	if id := row.Metadata.ConversationID; id != "" {
		live, fields, err := s.namedSessionLive(tx, row, id)
		if errors.Is(err, errTargetMissing) && s.neverDeletedTarget(row) {
			return "", nil, s.checkMissingTarget(tx, row, id)
		}
		return live, fields, err
	}
	// Without a target, time overlap alone cannot identify the recording device.
	if row.Metadata.ClientDeviceID == "" {
		return "", nil, nil
	}
	if row.MatchesDevice() && row.DeviceTarget != nil && *row.DeviceTarget != "" {
		return s.deviceSessionLive(tx, row)
	}
	return s.scanDevice(tx, user, row)
}

// scanDevice finds the device's live recording. A session's own v3 rows are
// recordings too, so it looks past them.
func (s SessionWriter) scanDevice(tx *docstore.Tx, user docstore.Ref, row session.Session) (string, map[string]any, error) {
	const path = "initialize"
	overlap := docstore.GroupScan{Collection: "conversations", Limit: 16,
		Filters: []docstore.Filter{
			{Field: "recording", Operator: "==", Value: true},
			{Field: "client_device_id", Operator: "==", Value: row.Metadata.ClientDeviceID},
			{Field: "started_at", Operator: "<=", Value: partTime(row.CaptureEnd)},
		},
		Orders: []docstore.ScanOrder{{Field: "started_at", Descending: true}},
		Fields: []string{"started_at", "finished_at", "recording", "deleted", "uses_custom_stt",
			"record_lane_owner", "record_audio_closed", "is_locked", "data_protection_level", sessionBinding, sessionRevision}}
	var id string
	var fields map[string]any
	reads := 0
	err := tx.ScanChildrenEach(user, overlap, func(match docstore.ScanRow) (bool, error) {
		reads++
		if found := relativeConversation(match.Path); match.Fields[sessionBinding] != found {
			if liveOverlap(match.Fields, row) {
				id, fields = found, match.Fields
			}
			return true, nil
		}
		return false, nil
	})
	s.count(path, "read", max(1, reads))
	return id, fields, err
}

var errTargetMissing = fmt.Errorf("named conversation is missing: %w", session.ErrInitializeRefused)

// neverDeletedTarget reports that a missing conversation is recent enough for its owner's
// deletion to have left a tombstone, which is kept for 30 days. The server removes a live
// conversation that stayed empty and leaves none. checkMissingTarget reads the records of
// other deletions. The hour lets a slow live row still appear. A start later than the audio's
// arrival comes from a wrong phone clock, which would hide the recording's age.
func (s SessionWriter) neverDeletedTarget(row session.Session) bool {
	kind, _ := row.Kind.Normalize()
	now, start := s.Clock.Now(), partTime(row.CaptureStart)
	return kind == session.ExternalUpload && !row.LastChunkAt.IsZero() && now.Sub(row.LastChunkAt) >= time.Hour &&
		!start.After(row.LastChunkAt.Add(phoneClockLead)) && now.Sub(start) <= lostMatchAge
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
		return "", nil, errTargetMissing
	}
	if current["deleted"] == true {
		if merged(current) {
			// The recording was merged away. These words start their own conversation.
			return "", current, nil
		}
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

func closedNative(doc map[string]any) bool {
	return doc["record_lane_owner"] == "batch_live_v1" && truthy(doc["record_audio_closed"])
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

// newScopes collects a write's new speaker scopes, or is nil when nobody observes them.
func (s SessionWriter) newScopes(row session.Session) map[string]bool {
	if row.Metadata.UntrustedCapture || s.ObserveCaptureText == nil && s.ObserveAmbientText == nil {
		return nil
	}
	return make(map[string]bool)
}

func (s SessionWriter) readBoundSession(tx *docstore.Tx, ref docstore.Ref, row session.Session) (map[string]any, error) {
	var stored map[string]any
	found, err := s.read(tx, "flush", ref, &stored)
	if err != nil {
		return nil, err
	}
	kind, _ := row.Kind.Normalize()
	follows := merged(stored) && kind != session.NativeRecord
	if !found || (truthy(stored["deleted"]) && !follows) || value[string](stored, sessionBinding) != row.ID {
		return nil, lostSession(row, found, stored)
	}
	return stored, nil
}

func (s SessionWriter) observeFlush(row session.Session, chunks []session.Chunk, added map[string]bool, err error) error {
	if err != nil || len(added) == 0 {
		return err
	}
	now := s.Clock.Now()
	for _, c := range chunks {
		// A vendor result without speaker turns gets the "sync:" scope (BuildAssignmentSegments).
		turns, words := added["final:batch:"+string(c.Key)], added["sync:"+string(c.Key)]
		if !turns && !words || c.ReceivedAt.IsZero() || now.Before(c.ReceivedAt) {
			continue
		}
		captured := partTime(c.CaptureEnd)
		lag := c.ReceivedAt.Sub(captured)
		if s.ObserveCaptureText != nil {
			s.ObserveCaptureText(now.Sub(captured), lag)
		}
		if s.ObserveAmbientText != nil && turns && row.Finish == nil && lag >= 0 && lag <= 15*time.Minute {
			s.ObserveAmbientText(now.Sub(c.ReceivedAt).Seconds())
		}
	}
	return nil
}

// addScopes records the speaker scopes in segments that previous did not have.
func addScopes(added map[string]bool, segments, previous []any) {
	for _, scope := range speakerScopes(segments) {
		added[scope] = true
	}
	for _, scope := range speakerScopes(previous) {
		delete(added, scope)
	}
}

// sessionFields encodes the next revision. inParts says the transcript is stored in parts,
// where Python limits speaker sidecars per part rather than across the conversation.
func (s SessionWriter) sessionFields(row session.Session, spans []rules.SessionSpan, stored map[string]any, added map[string]bool, inParts bool) (map[string]any, error) {
	logical, err := decode(s.Codec, row.UID, stored)
	if err != nil {
		return nil, err
	}
	clockOrigin := partTime(row.CaptureStart)
	closeAt := partTime(row.CaptureEnd)
	finish := closeAt
	if row.Live {
		clockOrigin = value[time.Time](stored, "started_at")
		// A closed native recording's end is the audio its batch admission must prove, so uploads never move it.
		current := value[time.Time](stored, "finished_at")
		if current.After(finish) || (closedNative(stored) && !current.IsZero()) {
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
		addScopes(added, wireSegments, value[[]any](logical, transcriptField))
	}
	fields := map[string]any{
		"transcript_segments": wireSegments, "started_at": clockOrigin, "finished_at": finish,
		"sync_recorded_end_at": closeAt,
		"has_content":          len(segments) > 0, "sync_batch_session_revision": row.Revision,
		"sync_content_revision":     value[int64](stored, "sync_content_revision") + 1,
		"go_batch_last_accepted_at": row.LastChunkAt,
		"data_protection_level":     value[string](stored, "data_protection_level"),
	}
	if stored["home_list_transcript"] != nil || stored["home_list_transcript_source_version"] != nil {
		fields["home_list_transcript"], fields["home_list_transcript_source_version"] = docstore.DeleteField, docstore.DeleteField
	}
	switch {
	case stored["recording"] != true:
		completeFirstText(fields, row, stored, s.Clock.Now())
		rules.RearmSummary(stored, fields, s.Clock.Now())
		announceNewWords(fields, stored, value[[]any](logical, transcriptField), wireSegments)
	case len(segments) > 0 || row.Live:
		rules.PublishSessionV3(fields, stored, !row.Live, s.Clock.Now())
	}
	if row.Metadata.UntrustedCapture {
		fields["capture_time_trust"] = "untrusted"
	}
	if isPrePairingQuarantined(stored) {
		clear(added)
		stampQuarantineFields(fields, stored, nil, s.Clock.Now())
	}
	r := encoder{codec: s.Codec, owner: row.UID, now: s.Clock.Now(), summaryLane: "batch", sidecarsPerPart: inParts}
	remove, err := r.protect(fields, stored)
	if err != nil {
		return nil, err
	}
	for _, field := range remove {
		fields[field] = nil
	}
	if s.RecordingReads {
		stampTranscript(fields, row.ID, len(segments))
	}
	omitUnchangedAuthority(fields, stored)
	return fields, nil
}
