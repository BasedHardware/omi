package batchfollow

import (
	"context"
	"errors"
	"math"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// SessionOutbox reuses the Python sync reprocessing row and wake protocol.
type SessionOutbox struct {
	Docs   *docstore.Store
	Policy EnrichmentPolicy
	Tasks  *NamedTasks
	Count  func(path, operation string, n int)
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
	token := digest("session\x00" + row.ID + "\x00" + rowID)[:32]
	var task *EnrichmentTask
	var replay bool
	var settled session.SummaryDisposition
	err = s.Docs.Fenced(ctx, a, row.UID, func(tx *docstore.Tx) error {
		task = nil
		settled = session.SummaryDeferred
		current, old, readErr := s.summaryInputs(tx, conversation, ref, row.ID)
		if readErr != nil {
			return readErr
		}
		replay = old["go_session_summary"] == row.ID
		// The consumer can finish before the SQL acceptance receipt commits.
		if replay && old["dormant"] == true && old["summary_seen"] == true {
			settled = session.SummaryAlreadyAccepted
			return nil
		}
		// Only the same session or the finalization owner keeps dormancy
		// closed. A new session can reopen an ordinary Python settlement.
		if outboxParked(old) || (old["dormant"] == true && (replay || old["finalization_owner_parked"] == true)) {
			settled = session.SummaryParked
			return nil
		}
		patch, patchErr := s.sessionSummaryPatch(tx, ref, current, old, row, rowID, token, now)
		if patchErr != nil {
			return patchErr
		}
		task, patchErr = summaryWake(patch, rowID, token)
		return patchErr
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		s.count("read") // The deletion marker blocked the callback.
		return session.SummaryDeferred, session.ErrDeleted
	}
	if err != nil {
		return session.SummaryDeferred, err
	}
	if task == nil {
		return settled, nil
	}
	return s.dispatchSummary(ctx, a, task, replay)
}

// Repair can rotate the token before the SQL receipt commits. Confirm the
// current named wake without changing the outbox or reusing an obsolete token.
func summaryWake(patch document, rowID, sessionToken string) (*EnrichmentTask, error) {
	token := field[string](patch, "task_token")
	if token == "" {
		return nil, session.ErrInvalid
	}
	name := "sr-" + rowID + "-" + token
	// Keep the original Go task name on retries, even if a new session
	// inherited a previous repair generation.
	if generation := field[int64](patch, "wake_generation"); token != sessionToken && generation > 0 {
		name += "-repair-" + strconv.FormatInt(generation, 10)
	}
	due := time.Unix(int64(math.Ceil(number(patch["due_at"]))), 0).UTC()
	return &EnrichmentTask{Dispatch: dispatchOf(patch), Name: name, RowID: rowID, Token: token, DueAt: due}, nil
}

func (s SessionOutbox) dispatchSummary(ctx context.Context, a queue.Admitting, task *EnrichmentTask, replay bool) (session.SummaryDisposition, error) {
	if s.Tasks == nil || s.Tasks.Client == nil || !task.Dispatch.valid() {
		return session.SummaryUnconfigured, nil
	}
	payload := taskPayload{Kind: "sync_reprocess", Key: task.RowID, Token: task.Token}
	// A previous attempt may have crashed after staging but before sending.
	if err := s.Tasks.send(ctx, a, task.Dispatch, task.Name, task.DueAt, payload); err != nil {
		return session.SummaryDeferred, err
	}
	if replay {
		return session.SummaryAlreadyAccepted, nil
	}
	return session.SummaryAccepted, nil
}

func (s SessionOutbox) sessionSummaryPatch(tx *docstore.Tx, ref docstore.Ref, current, old document, row session.Session, rowID, token string, now time.Time) (document, error) {
	if old["go_session_summary"] == row.ID {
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
func (s SessionOutbox) summaryInputs(tx *docstore.Tx, conversation, ref docstore.Ref, id string) (document, document, error) {
	var current, old document
	path, reads := "summary", 2 // Deletion fence and conversation.
	if s.Count != nil {
		defer func() { s.Count(path, "read", reads) }()
	}
	found, err := tx.Get(conversation, &current)
	if err != nil {
		return nil, nil, err
	}
	if !found || current["deleted"] == true {
		return nil, nil, session.ErrDeleted
	}
	reads++
	if _, err = tx.Get(ref, &old); err != nil {
		return nil, nil, err
	}
	if old["go_session_summary"] == id {
		path = "summary_replay"
	}
	return current, old, nil
}
