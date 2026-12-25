package actionitemstore

import (
	"context"
	"log/slog"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// mirrorLimit bounds the mirrors of one write, which outlive a request whose caller has left.
const mirrorLimit = 30 * time.Second

// committedOwner is the owner of a task write that already committed. It is live for as
// long as the mirror may run; Fenced still refuses an account that is being deleted.
type committedOwner struct {
	owner string
	live  func() error
}

func (o committedOwner) Tenant() string { return o.owner }
func (o committedOwner) Err() error     { return o.live() }

// As in database/action_items.py, a failed mirror cannot fail the committed task.
// A separate fenced transaction reads the latest array on every Firestore retry.
func (s *Store) mirrorCompletion(ctx context.Context, call apix.Call, id string, task rules.Fields, done bool) {
	conversation := task.Text(rules.FieldConversationID)
	if conversation == "" {
		return
	}
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, conversationsCollection, conversation)
	if err != nil {
		return
	}
	changed := false
	err = s.docs.Fenced(ctx, committedOwner{owner: owner, live: ctx.Err}, owner, func(tx *docstore.Tx) error {
		var raw map[string]any
		found, readErr := tx.Get(ref, &raw)
		if readErr != nil {
			return readErr
		}
		changed = false
		if !found {
			return nil
		}
		rows := rules.MirrorCompletion(raw, id, task.Text(rules.FieldDescription), done, s.clock.Now())
		changed = rows != nil
		if !changed {
			return nil
		}

		return tx.Update(ref, map[string]any{"structured.action_items": rows, "user_action_items_revision": randomHex()})
	})
	if err != nil {
		slog.WarnContext(ctx, "task completion was not copied to its conversation")
		return
	}
	if !changed {
		return
	}
	s.invalidatePeopleStats(ctx, owner)
	if s.cfg.SyncConversation != nil {
		s.cfg.SyncConversation(ctx, call, conversation)
	}
}

func (s *Store) invalidatePeopleStats(ctx context.Context, owner string) {
	bounded, cancel := s.bounded(ctx)
	defer cancel()
	// The people stats generation expires after one day, as in people_stats_cache.py.
	if _, err := s.redis.Do(bounded, "SET", "people_stats:v1:"+owner+":generation", randomHex(), "EX", "86400"); err != nil {
		return
	}
}

// Ordinary updates match legacy rows by the previous wording. Sync and linked
// updates use the committed description, as Python reads the task again.
// Nothing repeats a mirror, so all of them share a deadline of their own and a failure is
// logged.
func (s *Store) mirrorWrites(ctx context.Context, call apix.Call, mutation rules.Mutation, ids []string, current []rules.Fields, writes []rules.Write) {
	ctx, cancel := pg.Cleanup(ctx, mirrorLimit)
	defer cancel()
	for i, write := range writes {
		if done, ok := write.Fields[rules.FieldCompleted].(bool); ok && write.Changed {
			task := current[i]
			_, goal := write.Fields[rules.FieldGoalID]
			_, stream := write.Fields[rules.FieldWorkstreamID]
			if mutation == rules.MutationSync || goal || stream {
				task = write.After
			}
			s.mirrorCompletion(ctx, call, ids[i], task, done)
		}
	}
}
