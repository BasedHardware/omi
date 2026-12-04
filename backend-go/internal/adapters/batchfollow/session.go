package batchfollow

import (
	"context"
	"errors"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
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

func (s SessionOutbox) EnqueueSession(ctx context.Context, a queue.Admitting, row session.Session, now time.Time) error {
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != row.UID {
		return docstore.ErrOwnerMismatch
	}
	cid := row.ConversationID
	conversation, err := docstore.Doc("users", row.UID, "conversations", cid)
	if err != nil {
		return err
	}
	rowID := digest(row.UID + "\x00" + cid)
	ref, err := docstore.Doc(outboxCollection, rowID)
	if err != nil {
		return err
	}
	token := digest("session\x00" + row.ID + "\x00" + rowID)[:32]
	var task *EnrichmentTask
	attempts := 0
	err = s.Docs.Fenced(ctx, a, row.UID, func(tx *docstore.Tx) error {
		task = nil
		attempts++
		s.count("read") // Fenced deletion marker.
		var current, old document
		s.count("read")
		found, err := tx.Get(conversation, &current)
		if err != nil {
			return err
		}
		if !found || current["deleted"] == true {
			return session.ErrDeleted
		}
		s.count("read")
		if _, err := tx.Get(ref, &old); err != nil {
			return err
		}
		var patch document
		if old["go_session_summary"] == row.ID {
			patch = old
		} else {
			part := batch.FollowupPart{ID: batch.EffectID{Authority: batch.Authority{Owner: batch.Owner{ID: row.UID}}},
				Language: field[string](current, "language")}
			if part.Language == "" {
				part.Language = "multi"
			}
			patch, _, err = s.Policy.updateOutbox(old, part, cid, cid, rowID, token, epochSeconds(now))
			if err != nil {
				return err
			}
			if outboxParked(patch) || patch["dormant"] == true {
				return nil
			}
			// The SQL gate has already waited the entire quiet interval.
			patch["due_at"], patch["task_due_at"] = epochSeconds(now), epochSeconds(now)
			patch["go_session_summary"], patch["task_token"] = row.ID, token
			s.count("write")
			if err := tx.Set(ref, patch); err != nil {
				return err
			}
		}
		if dispatch := dispatchOf(patch); dispatch.valid() && patch["dormant"] != true && patch["task_token"] == token {
			due := time.Unix(int64(math.Ceil(number(patch["due_at"]))), 0).UTC()
			task = &EnrichmentTask{Dispatch: dispatch, Name: "sr-" + rowID + "-" + token, RowID: rowID, Token: token, DueAt: due}
		}
		return nil
	})
	if attempts == 0 {
		s.count("read")
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return session.ErrDeleted
	}
	if err != nil || task == nil || s.Tasks == nil {
		return err
	}
	payload := taskPayload{Kind: "sync_reprocess", Key: task.RowID, Token: task.Token}
	return s.Tasks.send(ctx, a, task.Dispatch, task.Name, task.DueAt, payload)
}
