package batchfollow

import (
	"context"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Index uses the current durable row at the receiving index service. Donor
// removals are conditional on the current row still being absent or a redirect.
type Index interface {
	InvalidatePeople(ctx context.Context, g queue.Guarded, owner, operation string) error
	ConvergeSearch(ctx context.Context, g queue.Guarded, owner, conversation, operation string) error
}

// Tasks submits named deliveries. An already-existing name counts as success.
type Tasks interface {
	WakeEnrichment(ctx context.Context, g queue.Guarded, task EnrichmentTask) error
	WakeV3(ctx context.Context, g queue.Guarded, owner, wakeName string) error
}

// StopQuiet retires a quiet check unless the conversation has reopened since
// assignment (backend/database/quiet_check_retirement.py:98-132).
func (s Store) StopQuiet(ctx context.Context, g queue.Guarded, part batch.FollowupPart) error {
	now := s.Clock.Now().UTC()
	donors, err := s.donors(ctx, g, part)
	if err != nil {
		return err
	}
	for _, cid := range unique(slices.Concat(part.Outputs, donors)) {
		if err := s.stopQuiet(ctx, g, part, cid, now); err != nil {
			return err
		}
	}
	return nil
}

func (s Store) stopQuiet(ctx context.Context, g queue.Guarded, part batch.FollowupPart, cid string, now time.Time) error {
	uid := part.ID.Authority.Owner.ID
	id := "quiet-" + digest(uid+"\x00"+cid)
	return s.fenced(ctx, g, part, func(tx *docstore.Tx) error {
		job, err := get(tx, "conversation_finalization_jobs", id)
		if err != nil || job["kind"] != "listen_quiet_check" {
			return err
		}
		if _, indexed := job["reconcile_after_at"]; job["status"] == "quiet_done" && !indexed {
			return nil
		}
		row, err := get(tx, "users", uid, "conversations", cid)
		if err != nil || quietStillOwed(row) {
			return err
		}
		ref, err := docstore.Doc("conversation_finalization_jobs", id)
		if err != nil {
			return err
		}
		delete(job, "reconcile_after_at")
		job["status"] = "quiet_done"
		job["updated_at"] = now
		return tx.Set(ref, job)
	})
}

func quietStillOwed(row document) bool {
	return row["status"] == "in_progress" && row["deleted"] != true && row["discarded"] != true &&
		field[string](row, "sync_merged_into") == "" && field[string](row, "finalization_job_id") == ""
}

// ConvergeIndex invalidates people stats and converges donor and output search
// records from current state (backend/database/conversations.py:6019-6032).
func (s Store) ConvergeIndex(ctx context.Context, g queue.Guarded, part batch.FollowupPart) error {
	if s.Index == nil {
		return ErrConfiguration
	}
	uid := part.ID.Authority.Owner.ID
	donors, err := s.donors(ctx, g, part)
	if err != nil {
		return err
	}
	if err := s.Index.InvalidatePeople(ctx, g, uid, g.Operation("people")); err != nil {
		return err
	}
	seen := make(map[string]bool)
	for _, cid := range slices.Concat(donors, part.Outputs) {
		if seen[cid] {
			continue
		}
		seen[cid] = true
		if err := s.Index.ConvergeSearch(ctx, g, uid, cid, g.Operation("search:"+cid)); err != nil {
			return err
		}
	}
	return nil
}

func (s Store) donors(ctx context.Context, g queue.Guarded, part batch.FollowupPart) ([]string, error) {
	uid := g.Tenant()
	var donors []string
	err := s.fenced(ctx, g, part, func(tx *docstore.Tx) error {
		donors = slices.Clone(part.Donors)
		for _, id := range part.Outputs {
			_, row, err := resolve(tx, uid, id, true)
			if err != nil {
				return err
			}
			for _, v := range field[[]any](row, "sync_merged_from") {
				if id, ok := v.(string); ok {
					donors = append(donors, id)
				}
			}
		}
		return nil
	})
	return unique(donors), err
}

// DispatchV3 marks current recordings pending before a named wake. The mark is
// receipted so a lost wake response cannot reopen a recording the builder drained.
func (s Store) DispatchV3(ctx context.Context, g queue.Guarded, part batch.FollowupPart) error {
	for _, from := range part.Outputs {
		op := g.Operation("v3:" + from)
		name, err := s.markV3(ctx, g, part, from, op, false)
		if err != nil {
			return err
		}
		if name != "" {
			if s.Tasks == nil {
				return ErrConfiguration
			}
			if err := s.Tasks.WakeV3(ctx, g, g.Tenant(), name); err != nil {
				return err
			}
		}
	}
	return nil
}

func (s Store) markV3(ctx context.Context, g queue.Guarded, part batch.FollowupPart, from, op string, playback bool) (string, error) {
	uid := g.Tenant()
	ledger, err := s.ledger(part)
	if err != nil {
		return "", err
	}
	now := s.Clock.Now().UTC()
	var name string
	err = s.fenced(ctx, g, part, func(tx *docstore.Tx) error {
		row, err := readLedger(tx, ledger)
		if err != nil {
			return err
		}
		cid, current, err := resolve(tx, uid, from, true)
		if err != nil {
			return err
		}
		name = ""
		if current["recording"] != true {
			return nil
		}
		ops := field[document](field[document](row, "batch_go"), "v3")
		if previous := field[string](ops, op); previous != "" {
			name = previous
			return nil
		}
		name = v3TaskName(uid, cid, now, playback)
		if err := markPending(tx, uid, cid, current, now); err != nil {
			return err
		}
		return tx.Update(ledger, document{"batch_go.v3." + op: name})
	})
	return name, err
}

func markPending(tx *docstore.Tx, uid, cid string, current document, now time.Time) error {
	since := field[time.Time](current, "v3_pending_since")
	if current["v3_pending"] == true && !since.IsZero() {
		return nil
	}
	ref, err := docstore.Doc("users", uid, "conversations", cid)
	if err != nil {
		return err
	}
	if since.IsZero() {
		since = now
	}
	return tx.Update(ref, document{"v3_pending": true, "v3_pending_since": since})
}

func v3TaskName(uid, cid string, now time.Time, playback bool) string {
	name := "conversations-v3-" + digest(uid)[:32] + "-" + strconv.FormatInt(now.Unix()/60, 10)
	if playback {
		name += "-wake-" + digest("sync-playback:" + cid)[:32]
	}
	return name
}
