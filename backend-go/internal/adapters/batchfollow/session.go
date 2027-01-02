package batchfollow

import (
	"context"
	"errors"
	"log/slog"
	"maps"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A conversation whose late words landed this long after its end is old news.
const lateQuietAfter = 24 * time.Hour

// SessionOutbox reuses the Python sync reprocessing row and wake protocol.
type SessionOutbox struct {
	// Submit is set only when an authorized, registered native consumer exists.
	// Nil retains the Cloud Tasks producer, including every deployed worker.
	Submit func(session.Session, string, int64) error
	// Admission controls new SQL jobs only. A nil gate keeps Python dispatch.
	Admit func(string) bool
	// Observe runs once after a successful transaction, never on a retried read.
	Observe        func(session.Session, map[string]any, map[string]any, time.Time, bool)
	Docs           *docstore.Store
	Policy         EnrichmentPolicy
	Tasks          *NamedTasks
	Count          func(path, operation string, n int)
	MeasureSummary bool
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
	rowID := digest(row.UID + "\x00" + row.ConversationID)
	conversation, ref, err := summaryRefs(row, rowID)
	if err != nil {
		return session.SummaryDeferred, err
	}
	var version int64
	var source, obligation document
	var task *EnrichmentTask
	var replay bool
	var settled session.SummaryDisposition
	reopened := row.SummaryReopened
	err = s.Docs.Fenced(ctx, a, row.UID, func(tx *docstore.Tx) error {
		task = nil
		settled = session.SummaryDeferred
		current, old, readErr := s.summaryInputs(tx, conversation, ref, row)
		if readErr != nil {
			return readErr
		}
		if row.ConversationID == row.ID && current["recording"] == true && current["v3_speech_landed_at"] != nil {
			// The session's own v3 row. Publishing it already woke the builder, which owns the notes.
			settled = session.SummaryAlreadyAccepted
			return nil
		}
		replay = sameSummary(old, row)
		if old, readErr = admitLate(current, old, &row, reopened, replay); readErr != nil {
			return readErr
		}
		if disposition, stop := summaryDisposition(row.Kind, current, old, replay); stop {
			settled = disposition
			return nil
		}
		patch, patchErr := s.sessionSummaryPatch(tx, ref, current, old, row, rowID, now)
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
			warnSummary(ctx, err)
			return session.SummaryDeferred, err
		}
		return session.SummaryDeferred, session.ErrDeleted
	}
	if refused(ctx, err) {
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

func summaryRefs(row session.Session, rowID string) (conversation, outbox docstore.Ref, err error) {
	if conversation, err = docstore.Doc("users", row.UID, "conversations", row.ConversationID); err == nil {
		outbox, err = docstore.Doc(outboxCollection, rowID)
	}
	return conversation, outbox, err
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
	if waits := field[document](old, "go_late"); !replay && old["dormant"] != true && waits["waiting"] == true && waits["version"] == old["version"] {
		// Python holds the last late request for the next day (its daily limit). That run
		// reads the whole conversation, so these words need no request of their own.
		return session.SummaryParked, true
	}
	// Only the same session or the finalization owner keeps dormancy
	// closed. A new session can reopen an ordinary Python settlement.
	if outboxParked(old) || (old["dormant"] == true && (replay || old["finalization_owner_parked"] == true)) {
		return session.SummaryParked, true
	}
	return session.SummaryDeferred, false
}

func (s SessionOutbox) nativeRoute(row session.Session, task *EnrichmentTask) bool {
	// The native writer replaces tasks. Only Python can leave a late rebuild's tasks alone.
	return !row.SummaryReopened && row.Revision > 0 && row.Flushed == row.Revision && task.Dispatch == s.Policy.Default && task.Dispatch.valid() && strings.HasSuffix(task.Dispatch.Handler, "/v2/enrichment/run")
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
	case errors.Is(err, docstore.ErrOwnerDeleting):
		cause = "account_deletion"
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
	if old["go_session_summary"] != row.ID {
		return false
	}
	if row.Kind != session.NativeRecord && old["go_session_revision"] == nil {
		// An older worker stored no revision. Only SQL knows whether words followed its request.
		return !row.SummaryReopened
	}
	return old["go_session_revision"] == row.Revision &&
		(row.Kind != session.NativeRecord || old["go_retention_generation"] == row.RetentionGeneration)
}

func summaryToken(row session.Session, rowID string) string {
	identity := row.ID + "\x00" + strconv.FormatInt(row.Revision, 10)
	if row.Kind == session.NativeRecord {
		identity += "\x00" + strconv.FormatInt(row.RetentionGeneration, 10)
	}
	return digest("session\x00" + identity + "\x00" + rowID)[:32]
}

// lateRefusalError names why late words may not rebuild a conversation's notes.
type lateRefusalError string

func (r lateRefusalError) Error() string { return "batchfollow: late words refused: " + string(r) }

func refused(ctx context.Context, err error) bool {
	refusal, late := errors.AsType[lateRefusalError](err)
	if late {
		slog.WarnContext(ctx, "go_batch_summary", "cause", string(refusal))
	}
	return late || errors.As(err, &session.ClosedError{})
}

// admitLate prepares the row for a new request. Late means that notes were requested
// before: SQL reopened the session, or this session's own request is on the row although
// its SQL receipt was lost. A hidden conversation stays hidden, because rebuilding it
// could show it and send its created webhook.
func admitLate(current, old document, row *session.Session, reopened, replay bool) (document, error) {
	if replay {
		return old, nil
	}
	row.SummaryReopened = reopened || (row.Kind != session.NativeRecord && old["go_session_summary"] == row.ID)
	switch {
	case !row.SummaryReopened:
	case current["discarded"] == true, current["sync_relevance"] == "review" && current["sync_relevance_user_kept"] != true:
		return nil, lateRefusalError("discarded")
	case current["is_locked"] == true:
		return nil, lateRefusalError("locked")
	}
	return reopenParked(old, current, *row), nil
}

// reopenParked lifts a stop that new words end. The age gate reopens as it does for
// Python's own sync, from the time of the words, so words that are themselves too old
// park again. An empty-output stop opens once for each new budget that the
// conversation's content write granted (rules.RearmSummary), so at most twice.
func reopenParked(old, current document, row session.Session) document {
	old = maps.Clone(old)
	if row.SummaryReopened && (old["age_gate_parked"] == true || old["deferred_reason"] == "age_gate_72h") {
		old["age_gate_parked"], old["deferred_reason"], old["deferred_since"] = nil, nil, nil
		old["age_gate_reopened_at"] = epochSeconds(row.LastResultAt)
	}
	rearms := number(current["summary_empty_rearms"])
	if old["summary_blocked_reason"] == "empty_output_exhausted" && current["summary_blocked_reason"] == nil && rearms > number(old["go_empty_rearms"]) {
		old["summary_blocked_reason"], old["summary_empty_failures"], old["go_empty_rearms"] = nil, 0, rearms
	}
	return old
}

// lateRequest tells Python how a late rebuild differs from its own sync. The answers are
// read before the rebuild writes and stay on the row, so a retry gets the same ones.
//
// tasks: notes are worded anew each time, so remaking tasks would copy the ones the owner
// has or bring back deleted ones. When the earlier notes made any, "keep" leaves them
// alone, and a task first spoken in the late words is missed.
//
// quiet: the words landed over a day after the conversation ended, too late to announce.
//
// extra: the notes were finished once already, so Python's shared daily limit applies.
//
// version: set when late words alone made the request. Python's off switch and daily limit
// apply only to that version, never to an open request that the late words joined.
func lateRequest(current, old document, row session.Session, version any) document {
	request := document{"tasks": "new", "version": nil,
		"quiet": row.Kind == session.NativeRecord || row.LastResultAt.Sub(field[time.Time](current, "finished_at")) > lateQuietAfter}
	notes := field[document](current, "structured")
	request["extra"] = current["summary_completed_at"] != nil || current["summary_output_present"] == true ||
		strings.TrimSpace(field[string](notes, "overview")) != ""
	made := field[[]any](notes, "action_items")
	if len(made) > 0 || current["action_item_refresh"] != nil || current["user_action_items_revision"] != nil {
		request["tasks"] = "keep"
	}
	before := field[document](old, "go_late")["version"]
	if old == nil || old["dormant"] == true || (before != nil && before == old["version"]) {
		request["version"] = version
	}
	return request
}

func (s SessionOutbox) sessionSummaryPatch(tx *docstore.Tx, ref docstore.Ref, current, old document, row session.Session, rowID string, now time.Time) (document, error) {
	token := summaryToken(row, rowID)
	if sameSummary(old, row) {
		// Bind a previously unconfigured row without renewing its version or due time.
		legacy := old["go_session_revision"] == nil // Its token had no revision.
		if (legacy || old["task_token"] == token) && old["dispatch"] == nil && s.Policy.Default.valid() {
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
	patch["go_session_revision"], patch["go_retention_generation"] = row.Revision, row.RetentionGeneration
	if row.Kind != session.NativeRecord {
		delete(patch, "go_retention_generation")
	}
	delete(patch, "go_summary_cohort")
	if s.MeasureSummary {
		patch["go_summary_cohort"] = true
	}
	delete(patch, "go_late")
	if row.SummaryReopened {
		patch["go_late"] = lateRequest(current, old, row, patch["version"])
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
	if sameSummary(old, row) {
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

// ChaseCard retries once per claimed deadline. Reusing the event's task name
// would silently deduplicate a dropped event even after the task had expired.
func (s SessionOutbox) ChaseCard(ctx context.Context, a queue.Admitting, cid string, deadline time.Time) error {
	if s.Tasks == nil || !s.Policy.Default.valid() {
		return ErrConfiguration
	}
	name := "chase-" + digest(a.Tenant() + "\x00" + cid)[:32] + "-" + strconv.FormatInt(deadline.Unix(), 10)
	return s.Tasks.send(ctx, a, s.Policy.Default, name, time.Time{}, taskPayload{Kind: "v3_chase", UID: a.Tenant(), Conversation: cid})
}
