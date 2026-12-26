package userstailstore

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (r *purgeRun) audio(ctx context.Context, row doc) (string, error) {
	ids := field[[]any](row, "conversation_ids")
	armed := field[time.Time](row, "armed_at")
	if len(ids) == 0 || armed.IsZero() {
		return "", errUnsupported
	}
	row["conversation_id"] = ids[len(ids)-1]
	if err := r.bind(row, ctx.Err); err != nil {
		return "", err
	}
	var erase []string
	for _, v := range ids {
		id, ok := v.(string)
		if !ok {
			return "", errUnsupported
		}
		allowed, err := r.erasable(ctx, id)
		if err != nil {
			return "", err
		}
		if allowed {
			erase = append(erase, id)
		}
	}
	outcome := "kept"
	if len(erase) > 0 {
		err := r.eraseChunks(ctx, erase)
		switch {
		case errors.Is(err, errHeld):
			outcome = "held"
		case errors.Is(err, errBusy):
			outcome = "busy"
		case err != nil:
			return "", err
		default:
			outcome = "erased"
		}
	}
	return r.finishAudio(ctx, ids, armed, outcome)
}

func (r *purgeRun) finishAudio(ctx context.Context, ids []any, armed time.Time, outcome string) (string, error) {
	err := r.fenced(ctx, func(tx *docstore.Tx) error {
		var current doc
		if _, e := tx.Get(r.ref, &current); e != nil {
			return e
		}
		if current["uid"] != r.owner.uid || current["generation"] != r.generation || !slices.Equal(field[[]any](current, "conversation_ids"), ids) {
			return errSuperseded
		}
		fields := r.audioDue(armed, outcome)
		if fields == nil {
			return tx.Delete(r.ref)
		}
		return tx.Update(r.ref, fields)
	})
	if errors.Is(err, errSuperseded) {
		return "superseded", nil
	}
	return outcome, err
}

func (r *purgeRun) audioDue(armed time.Time, outcome string) doc {
	fields := doc{"attempts": 0, "last_outcome": outcome}
	var due time.Time
	switch outcome {
	case "busy":
		fields["due_at"] = r.Clock.Now().Add(30 * time.Second)
		return fields
	case "held":
		due = r.Clock.Now().Add(time.Hour)
	default:
		for _, delay := range []time.Duration{time.Hour, 24 * time.Hour} {
			if at := armed.Add(delay); at.After(r.started) {
				due = at
				break
			}
		}
		if due.IsZero() {
			return nil
		}
	}
	fields["due_at"], fields["overdue_at"] = due, due.Add(time.Hour)
	return fields
}

func (r *purgeRun) audioRow(ctx context.Context, collection, id string) (doc, error) {
	ref, err := docstore.Doc("users", r.owner.uid, collection, id)
	if err != nil {
		return nil, err
	}
	rows, err := r.lookup(ctx, []docstore.Ref{ref})
	if err != nil {
		return nil, err
	}
	return rows[0].Fields, nil
}

func populated(v any) bool {
	switch x := v.(type) {
	case nil:
		return false
	case bool:
		return x
	case []any:
		return len(x) > 0
	case doc:
		return len(x) > 0
	case string:
		return x != ""
	case int64:
		return x != 0
	case float64:
		return x != 0
	default:
		return true
	}
}

func (r *purgeRun) erasable(ctx context.Context, id string) (bool, error) {
	row, err := r.audioRow(ctx, "conversations", id)
	if err != nil {
		return false, err
	}
	if row == nil {
		return true, nil
	}
	if populated(row["claims"]) || populated(row["v3_pending"]) || populated(row["v3_backfill_run"]) {
		return false, nil
	}
	if target := row["wal_duplicate_merge_target_v1"]; target != nil && target != r.cid {
		return false, nil
	}
	if !populated(row["sync_merged_into"]) {
		tomb, e := r.audioRow(ctx, "deleted_conversations", id)
		return tomb != nil, e
	}
	if row["v3_audio_erased"] != true {
		return false, nil
	}
	seen := map[string]bool{}
	for row != nil {
		if !populated(row["deleted"]) {
			return false, nil
		}
		seen[id] = true
		id = field[string](row, "sync_merged_into")
		if id == "" || strings.Contains(id, "/") || seen[id] || len(seen) > 16 {
			return true, nil
		}
		row, err = r.audioRow(ctx, "conversations", id)
		if err != nil {
			return false, err
		}
	}
	return true, nil
}

func (r *purgeRun) eraseChunks(ctx context.Context, ids []string) error {
	if r.DeleteChunks == nil && (r.Objects == nil || len(r.Archives) == 0) {
		return errUnsupported
	}
	if err := r.acquire(ctx, r.token); err != nil {
		return err
	}
	var err error
	state := "completed"
	for _, id := range ids {
		if err = r.chunks(ctx, "chunks/"+r.owner.uid+"/"+id+"/"); err != nil {
			state = "failed"
			break
		}
	}
	release := r.fenced(ctx, func(tx *docstore.Tx) error {
		gate, e := r.gateOwner(tx, r.token)
		if e != nil {
			return e
		}
		if gate["remote_inflight"] == true {
			return errInFlight
		}
		return tx.Update(r.gate, doc{"state": state, "finished_at": r.Clock.Now(), "audio_recover_at": docstore.DeleteField})
	})
	return errors.Join(err, release)
}
