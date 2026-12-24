package batchfollow

import (
	"context"
	"errors"
	"log/slog"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// SessionOutbox reuses the Python sync reprocessing row and wake protocol.
type SessionOutbox struct {
	// Submit is set only when an authorized, registered native consumer exists.
	// Nil retains the Cloud Tasks producer, including every deployed worker.
	Submit func(session.Session, string, int64) error
	// Admission controls new SQL jobs only. A nil gate keeps Python dispatch.
	Admit func(string) bool
	// Observe runs once after a successful transaction, never on a retried read.
	Observe func(session.Session, map[string]any, map[string]any, time.Time, bool)
	Docs    *docstore.Store
	Policy  EnrichmentPolicy
	Tasks   *NamedTasks
	Count   func(path, operation string, n int)
}

func (s SessionOutbox) count(operation string) {
	if s.Count != nil {
		s.Count("summary", operation, 1)
	}
}

// EnqueueSession records a summary obligation and wakes the dispatcher when configured.
func (s SessionOutbox) EnqueueSession(ctx context.Context, a queue.Admitting, row session.Session, now time.Time) (session.SummaryDisposition, error) {
	if err := a.Err(); err != nil {
		return session.SummaryDeferred, err
	}
	if a.Tenant() != row.UID {
		return session.SummaryDeferred, docstore.ErrOwnerMismatch
	}
	cid := row.ConversationID
	conversation, err := docstore.Doc("users", row.UID, "conversations", cid)
	if err != nil {
		return session.SummaryDeferred, err
	}
	rowID := digest(row.UID + "\x00" + cid)
	ref, err := docstore.Doc(outboxCollection, rowID)
	if err != nil {
		return session.SummaryDeferred, err
	}
	identity := row.ID
	if row.Kind == session.NativeRecord {
		identity += "\x00" + strconv.FormatInt(row.Revision, 10) + "\x00" + strconv.FormatInt(row.RetentionGeneration, 10)
	}
	token := digest("session\x00" + identity + "\x00" + rowID)[:32]
	var version int64
	var source, obligation document
	var task *EnrichmentTask
	var replay bool
	var settled session.SummaryDisposition
	err = s.Docs.Fenced(ctx, a, row.UID, func(tx *docstore.Tx) error {
		task = nil
		settled = session.SummaryDeferred
		current, old, readErr := s.summaryInputs(tx, conversation, ref, row)
		if readErr != nil {
			return readErr
		}
		if cid == row.ID && current["recording"] == true && current["v3_speech_landed_at"] != nil {
			// The session's own v3 row. Publishing it already woke the builder, which owns the notes.
			settled = session.SummaryAlreadyAccepted
			return nil
		}
		replay = sameSummary(old, row)
		if disposition, stop := summaryDisposition(row.Kind, current, old, replay); stop {
			settled = disposition
			return nil
		}
		patch, patchErr := s.sessionSummaryPatch(tx, ref, current, old, row, rowID, token, now)
		if patchErr != nil {
			return patchErr
		}
		source, obligation = current, patch
		version = field[int64](patch, "version")
		task, patchErr = summaryWake(patch, rowID)
		return patchErr
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		s.count("read") // The deletion marker blocked the callback.
		// Account deletion can be cancelled. ErrDeleted would permanently
		// retire this upload session and refuse subsequent audio.
		if kind, _ := row.Kind.Normalize(); kind == session.ExternalUpload {
			return session.SummaryDeferred, err
		}
		return session.SummaryDeferred, session.ErrDeleted
	}
	if errors.As(err, &session.ClosedError{}) {
		return session.SummaryParked, nil
	}
	if err != nil {
		warnSummary(ctx, err)
		return session.SummaryDeferred, err
	}
	if task == nil {
		return settled, nil
	}
	s.observeSummary(row, source, obligation, now, task, replay)
	return s.submitSummary(ctx, a, row, task, version, replay)
}

func (s SessionOutbox) observeSummary(row session.Session, source, obligation document, now time.Time, task *EnrichmentTask, replay bool) {
	if s.Observe != nil && !replay {
		s.Observe(row, source, obligation, now, s.nativeRoute(row, task))
	}
}

func (s SessionOutbox) submitSummary(ctx context.Context, a queue.Admitting, row session.Session, task *EnrichmentTask, version int64, replay bool) (session.SummaryDisposition, error) {
	if s.Submit != nil && s.Admit != nil && s.nativeRoute(row, task) && s.Admit(row.UID) {
		if err := s.Submit(row, task.Token, version); err != nil {
			return session.SummaryDeferred, err
		}
		return session.SummaryAccepted, nil
	}
	return s.dispatchSummary(ctx, a, task, replay)
}

// A true result ends the transaction without staging another wake.
func summaryDisposition(kind session.Kind, current, old document, replay bool) (session.SummaryDisposition, bool) {
	// The consumer can finish before the SQL acceptance receipt commits.
	if replay && old["dormant"] == true && old["summary_seen"] == true {
		return session.SummaryAlreadyAccepted, true
	}
	if kind == session.NativeRecord && (session.RetainedCapture(current) || current["record_lane_owner"] != session.RecordLaneOwner) {
		return session.SummaryDeferred, true // Go still owes this revision after handback.
	}
	// Only the same session or the finalization owner keeps dormancy
	// closed. A new session can reopen an ordinary Python settlement.
	if outboxParked(old) || (old["dormant"] == true && (replay || old["finalization_owner_parked"] == true)) {
		return session.SummaryParked, true
	}
	return session.SummaryDeferred, false
}

func (s SessionOutbox) nativeRoute(row session.Session, task *EnrichmentTask) bool {
	return row.Revision > 0 && row.Flushed == row.Revision && task.Dispatch == s.Policy.Default && task.Dispatch.valid() && strings.HasSuffix(task.Dispatch.Handler, "/v2/enrichment/run")
}

// Repair can rotate the token before the SQL receipt commits. Confirm the
// current named wake without changing the outbox or reusing an obsolete token.
func summaryWake(patch document, rowID string) (*EnrichmentTask, error) {
	token := field[string](patch, "task_token")
	if token == "" {
		return nil, session.ErrInvalid
	}
	name := sessionWakeName(rowID, token, field[int64](patch, "wake_generation"))
	due := time.Unix(int64(math.Ceil(number(patch["due_at"]))), 0).UTC()
	return &EnrichmentTask{Dispatch: dispatchOf(patch), Name: name, RowID: rowID, Token: token, DueAt: due}, nil
}

func sessionWakeName(rowID, token string, generation int64) string {
	name := "sr-" + rowID + "-" + token
	// Repair can advance the generation without rotating the token. An old
	// task name can still return a conflict after that task was deleted.
	if generation > 0 {
		name += "-repair-" + strconv.FormatInt(generation, 10)
	}
	return name
}

func warnSummary(ctx context.Context, err error) {
	cause := "transaction"
	switch {
	case errors.Is(err, session.ErrDeleted):
		return
	case errors.Is(err, session.ErrInvalid):
		cause = "missing_token"
	case errors.Is(err, errTaskForbidden):
		cause = "task_forbidden"
	case errors.Is(err, errTaskUnavailable):
		cause = "task_unavailable"
	case errors.Is(err, ErrConfiguration):
		cause = "task_configuration"
	case errors.Is(err, context.DeadlineExceeded):
		cause = "deadline"
	case errors.Is(err, context.Canceled):
		cause = "cancelled"
	}
	slog.WarnContext(ctx, "go_batch_summary", "cause", cause)
}

func (s SessionOutbox) dispatchSummary(ctx context.Context, a queue.Admitting, task *EnrichmentTask, replay bool) (session.SummaryDisposition, error) {
	if s.Tasks == nil || s.Tasks.Client == nil || !task.Dispatch.valid() {
		slog.WarnContext(ctx, "go_batch_summary", "cause", "unconfigured")
		return session.SummaryUnconfigured, nil
	}
	payload := taskPayload{Kind: "sync_reprocess", Key: task.RowID, Token: task.Token}
	// A previous attempt may have crashed after staging but before sending.
	err := s.Tasks.send(ctx, a, task.Dispatch, task.Name, task.DueAt, payload)
	// Python can promote a row to a queue outside workerd's grant. A 403
	// confirms no wake was created there. Keep the row and its binding intact:
	// the configured consumer claims the same token under the same lease fence.
	if errors.Is(err, errTaskForbidden) && s.Policy.Default.valid() && s.Tasks.parent(task.Dispatch.Queue) != s.Tasks.parent(s.Policy.Default.Queue) {
		slog.WarnContext(ctx, "go_batch_summary", "cause", "stored_dispatch_forbidden")
		err = s.Tasks.send(ctx, a, s.Policy.Default, task.Name, task.DueAt, payload)
	}
	if err != nil {
		warnSummary(ctx, err)
		return session.SummaryDeferred, err
	}
	if replay {
		return session.SummaryAlreadyAccepted, nil
	}
	return session.SummaryAccepted, nil
}

// A repair may rotate the task token within one obligation. Compare the
// staged identity independently so only that obligation can reuse the repair.
func sameSummary(old document, row session.Session) bool {
	return old["go_session_summary"] == row.ID && (row.Kind != session.NativeRecord ||
		(old["go_session_revision"] == row.Revision && old["go_retention_generation"] == row.RetentionGeneration))
}

func (s SessionOutbox) sessionSummaryPatch(tx *docstore.Tx, ref docstore.Ref, current, old document, row session.Session, rowID, token string, now time.Time) (document, error) {
	if sameSummary(old, row) {
		// Bind a previously unconfigured row without renewing its version or due time.
		if old["task_token"] == token && old["dispatch"] == nil && s.Policy.Default.valid() {
			old["dispatch"] = s.Policy.Default.fields()
			s.count("write")
			return old, tx.Set(ref, old)
		}
		return old, nil
	}
	language := field[string](current, "language")
	if language == "" {
		language = "multi"
	}
	patch, _, policyErr := s.Policy.updateOutbox(old, row.UID, language, row.ConversationID, rowID, token, epochSeconds(now))
	if policyErr != nil {
		return nil, policyErr
	}
	if patch["dispatch"] == nil && s.Policy.Default.valid() {
		patch["dispatch"] = s.Policy.Default.fields()
	}
	// The SQL gate has already waited the entire quiet interval.
	patch["due_at"], patch["task_due_at"] = epochSeconds(now), epochSeconds(now)
	patch["go_session_summary"], patch["task_token"] = row.ID, token
	if row.Kind == session.NativeRecord {
		patch["go_session_revision"], patch["go_retention_generation"] = row.Revision, row.RetentionGeneration
	} else {
		delete(patch, "go_session_revision")
		delete(patch, "go_retention_generation")
	}
	kind, _ := row.Kind.Normalize()
	if kind == session.ExternalUpload && !row.LastChunkAt.IsZero() {
		patch["batch_rollout_engine"] = "go"
		patch["batch_rollout_accepted_at"] = epochSeconds(row.LastChunkAt)
	}
	s.count("write")
	if err := tx.Set(ref, patch); err != nil {
		return nil, err
	}
	return patch, nil
}

// Account separately for reads that recheck an existing obligation.
func (s SessionOutbox) summaryInputs(tx *docstore.Tx, conversation, ref docstore.Ref, row session.Session) (document, document, error) {
	var current, old document
	path, reads := "summary", 2 // Deletion fence and conversation.
	if s.Count != nil {
		defer func() { s.Count(path, "read", reads) }()
	}
	found, err := tx.Get(conversation, &current)
	if err != nil {
		return nil, nil, err
	}
	if found && current["deleted"] == true && field[string](current, "sync_merged_into") != "" {
		// The row that absorbed this one owns the summary.
		gone, goneErr := tx.ConversationDeleted(row.UID, row.ConversationID)
		if goneErr != nil {
			return nil, nil, goneErr
		}
		if !gone {
			return nil, nil, session.ClosedError{}
		}
	}
	if !found || current["deleted"] == true {
		return nil, nil, session.ErrDeleted
	}
	reads++
	if _, err = tx.Get(ref, &old); err != nil {
		return nil, nil, err
	}
	if old["go_session_summary"] == row.ID {
		path = "summary_replay"
	}
	return current, old, nil
}

// WakeV3 asks Python for a v3 builder pass after a publication committed its pending mark.
// It travels on the enrichment queue, the one queue the session worker may create tasks on.
func (s SessionOutbox) WakeV3(ctx context.Context, a queue.Admitting, row session.Session) error {
	if s.Tasks == nil || !s.Policy.Default.valid() {
		return ErrConfiguration
	}
	name := "v3-" + digest(row.UID + "\x00" + row.ID)[:32] + "-" + strconv.FormatInt(row.Revision, 10)
	return s.Tasks.send(ctx, a, s.Policy.Default, name, time.Time{}, taskPayload{Kind: "v3_wake", UID: row.UID, Conversation: row.ConversationID})
}

// SendSessionWake sends a post-commit hint through the existing trusted
// configuration. Never route using a caller-supplied URL or service account.
func (s SessionOutbox) SendSessionWake(ctx context.Context, g queue.Guarded, id, token string, due time.Time, generation int64) error {
	if s.Tasks == nil || !s.Policy.Default.valid() || len(id) != 64 || len(token) != 32 {
		return ErrConfiguration
	}
	return s.Tasks.send(ctx, g, s.Policy.Default, sessionWakeName(id, token, generation), due, taskPayload{Kind: "sync_reprocess", Key: id, Token: token})
}

// SendAudio asks Python to save one published session's playable audio. The
// session row owns the work, so a repeated or late task is harmless.
func (s SessionOutbox) SendAudio(ctx context.Context, g docstore.Live, uid, id string, revision int64, retry time.Time) error {
	if s.Tasks == nil || !s.Policy.Default.valid() {
		return ErrConfiguration
	}
	name := "ga-" + digest(uid+"\x00"+id) + "-" + strconv.FormatInt(revision, 10)
	if !retry.IsZero() {
		name += "-" + strconv.FormatInt(retry.Unix(), 10)
	}
	return s.Tasks.send(ctx, g, s.Policy.Default, name, time.Time{}, audioPayload{Kind: "go_session_audio", UID: uid, Session: id})
}
