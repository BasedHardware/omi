package pipelinehttpstore

import (
	"context"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s Store) builder(ctx context.Context, c apix.Call, w work) (claim, error) {
	w.Operation = c.Operation(action(w) + "-" + w.Owner)
	if w.Owner == "" {
		return claim{Work: w}, c.Err()
	}
	if w.TaskName != "" {
		w.Operation = digest(w.Action + "\x00" + w.Owner + "\x00" + w.TaskName)
	}
	w.Lock = token()
	var cl claim
	err := s.DB.Fenced(ctx, ownerGuard{c, w.Owner}, w.Owner, func(tx *docstore.Tx) error {
		cl = claim{Work: w}
		if err := privacy(tx, w.Owner, row{"conversation_id": w.Conversation}); err != nil {
			return err
		}
		if w.RunID != "" {
			return s.claimPartition(tx, &cl)
		}
		if w.TaskName == "" {
			return nil
		}
		ref, err := docstore.Doc("users", w.Owner, "pipeline_task_receipts", w.Operation)
		if err != nil {
			return err
		}
		var m row
		if _, err = tx.Get(ref, &m); err != nil {
			return err
		}
		if outcome := text(m["outcome"]); outcome != "" {
			cl.Stop = outcome
			return nil
		}
		if number(m["until"]) > seconds(s.Clock.Now()) {
			cl.Stop = "task_locked"
			return nil
		}
		return tx.Set(ref, row{"lock": w.Lock, "until": s.Clock.Now().Add(25 * time.Minute)})
	})
	if blocked(err) {
		return claim{Stop: "persistence_fenced"}, nil
	}
	return cl, err
}

func partition(tx *docstore.Tx, w work) (docstore.Ref, row, []any, string, error) {
	ref, err := docstore.Doc("users", w.Owner, "conversations_v3_backfill_runs", w.RunID)
	if err != nil {
		return ref, nil, nil, "", err
	}
	var run row
	found, err := tx.Get(ref, &run)
	if err != nil {
		return ref, nil, nil, "", err
	}
	parts := as[[]any](run["partitions"])
	stop := ""
	switch {
	case !found:
		stop = "unknown_run"
	case run["status"] != "planned" && run["status"] != "running":
		stop = text(run["status"])
		if stop == "" {
			stop = "stopped"
		}
	case w.Partition >= len(parts) || as[row](parts[w.Partition]) == nil:
		stop = "unknown_partition"
	case as[row](parts[w.Partition])["status"] == "committed":
		stop = "committed"
	}
	return ref, run, parts, stop, nil
}

func (s Store) claimPartition(tx *docstore.Tx, cl *claim) error {
	w := cl.Work
	ref, run, parts, stop, err := partition(tx, w)
	cl.Stop = stop
	if err != nil || stop != "" {
		return err
	}
	part := as[row](parts[w.Partition])
	if number(part["pipeline_until"]) > seconds(s.Clock.Now()) {
		cl.Stop = "task_locked"
		return nil
	}
	cl.Work.Epoch = int64(number(run["resumes"]))
	cl.Work.Operation = digest(w.Owner + "\x00" + w.RunID + "\x00" + strconv.Itoa(w.Partition) + w.Phase + strconv.FormatInt(cl.Work.Epoch, 10) + "\x00" + w.TaskName)
	part["pipeline_lock"] = w.Lock
	part["pipeline_until"] = s.Clock.Now().Add(25 * time.Minute)
	return tx.Update(ref, row{"partitions": parts, "status": "running"})
}

func (s Store) finishBuilder(ctx context.Context, c apix.Call, w work, r pipelinehttp.Result) error {
	if w.Owner == "" {
		return c.Err()
	}
	return s.DB.Fenced(ctx, ownerGuard{c, w.Owner}, w.Owner, func(tx *docstore.Tx) error {
		if err := privacy(tx, w.Owner, row{"conversation_id": w.Conversation}); err != nil {
			return err
		}
		if w.RunID != "" {
			return s.finishPartition(tx, w, r)
		}
		if w.TaskName == "" {
			return nil
		}
		ref, err := docstore.Doc("users", w.Owner, "pipeline_task_receipts", w.Operation)
		if err != nil {
			return err
		}
		var m row
		if _, err = tx.Get(ref, &m); err != nil {
			return err
		}
		if m["lock"] != w.Lock || number(m["until"]) <= seconds(s.Clock.Now()) {
			return docstore.ErrOwnerMismatch
		}
		switch r.Outcome {
		case "retry", "busy", "deferred", "lock", "claim", "":
			return tx.Delete(ref)
		default:
			return tx.Set(ref, row{"outcome": r.Outcome, "completed_at": s.Clock.Now()})
		}
	})
}

func (s Store) finishPartition(tx *docstore.Tx, w work, r pipelinehttp.Result) error {
	ref, run, parts, stop, err := partition(tx, w)
	if err != nil {
		return err
	}
	if stop != "" || number(run["resumes"]) != float64(w.Epoch) {
		return docstore.ErrOwnerMismatch
	}
	part := as[row](parts[w.Partition])
	if part["pipeline_lock"] != w.Lock || number(part["pipeline_until"]) <= seconds(s.Clock.Now()) {
		return docstore.ErrOwnerMismatch
	}
	delete(part, "pipeline_lock")
	delete(part, "pipeline_until")
	patch := row{"partitions": parts}
	switch r.Outcome {
	case "blocked":
		part["status"] = "blocked"
		patch["status"] = "blocked"
	case "draining":
		part["status"] = "draining"
	case "committed":
		part["status"] = "committed"
		all := true
		for _, v := range parts {
			if as[row](v)["status"] != "committed" {
				all = false
			}
		}
		if all {
			patch["status"] = "committed"
		}
	}
	return tx.Update(ref, patch)
}
