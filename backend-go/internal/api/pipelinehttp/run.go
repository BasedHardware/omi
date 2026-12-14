package pipelinehttp

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) execute(ctx context.Context, c apix.Call, w Work) (Result, error) {
	var a Artifact
	if w.BlobURI != "" {
		blob, err := p.Blobs.Read(ctx, c, w)
		if err != nil {
			return Result{}, err
		}
		a = blob
	}
	result, err := p.Executor.Execute(ctx, c, w, a)
	if err != nil {
		return Result{}, err
	}
	for _, wake := range result.Wakes {
		if err = p.Dispatcher.Dispatch(ctx, c, wake); err != nil {
			return Result{}, err
		}
	}
	return result, nil
}

func (p Ports) run(ctx context.Context, c apix.Call, w Work) (apix.Output, error) {
	claim, err := p.Store.Claim(ctx, c, w)
	if err != nil {
		return failure(err, "dependency_warming")
	}
	if claim.Rewake != nil {
		if dispatchErr := p.Dispatcher.Dispatch(ctx, c, *claim.Rewake); dispatchErr != nil {
			return failure(dispatchErr, "dependency_warming")
		}
	}
	if claim.Stop != "" {
		return stopped(w, claim.Stop, claim.Reason), nil
	}
	w = claim.Work
	r, execErr := p.execute(ctx, c, w)
	if execErr != nil {
		r = Result{Outcome: "retry"}
	}
	stop, err := p.Store.Finish(ctx, c, w, r)
	if err != nil {
		return failure(err, "persistence_fenced")
	}
	if stop != "" {
		return stopped(w, stop, ""), nil
	}
	if execErr != nil {
		return failure(execErr, "")
	}
	if w.RunID != "" && r.Outcome == "busy" {
		return retry("locked"), nil
	}
	if r.Outcome == "retry" {
		return retry(r.Reason), nil
	}
	return completed(w, r), nil
}

func failure(err error, reason string) (apix.Output, error) {
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return apix.Output{}, err
	}
	if reason == "" {
		return status(500, "retry", ""), nil
	}
	return retry(reason), nil
}

func stopped(w Work, s, reason string) apix.Output {
	if w.Kind == "batch_final_pass" {
		if s == "busy" {
			s = "stale"
		}
		if s == "deferred" {
			s = "deferred_not_due"
		}
	}
	if s == "task_locked" {
		return retry("locked")
	}
	if s == "stale" && w.Action != final && reason == "" {
		reason = "stale_token"
	}
	if s == "persistence_fenced" {
		return retry(s)
	}
	if w.Kind == "batch_final_pass" || strings.HasPrefix(w.Action, v3) {
		return response(200, Object{"outcome": s})
	}
	switch s {
	case "completed":
		return response(200, Object{"status": "acked", "job_status": "completed"})
	case "leased", "locked", "completion_conflict":
		return status(409, s, "")
	case "busy":
		if w.Action == final {
			return status(409, s, "")
		}
	case "retry":
		return status(500, s, "")
	}
	return status(200, s, reason)
}

func completed(w Work, r Result) apix.Output {
	switch w.Action {
	case batch + "metrics":
		return apix.Output{Status: 200, Raw: r.Metrics, Header: map[string]string{"Content-Type": "text/plain; version=0.0.4; charset=utf-8"}}
	case batch + "reconcile":
		return status(200, "reconciled", "")
	case batch + "recover-quarantine":
		if r.Outcome == "disabled" {
			return retry("kill_switch_off")
		}
	case batch + "shadow-project", v3 + "legacy-users", v3 + "backfill":
		if r.Projection != nil {
			return response(200, r.Projection)
		}
	case enrich + "sweep":
		return response(200, Object{"status": "swept", "counts": r.Counts})
	case v3 + "sweep":
		return response(200, Object{"enqueued": r.Enqueued, "backfill_started": r.Started})
	case v3 + "reconcile":
		targeted := w.Trigger != "" || w.Step != "" && w.Conversation != "" || w.Lane != "" || !w.Finish.IsZero()
		if targeted && (r.Outcome == "busy" || r.Outcome == "deferred") {
			return retry("locked")
		}
	case v3 + "memory":
		if r.Outcome == "lock" || r.Outcome == "claim" {
			return detail(503, "Owner busy; retry")
		}
	case final:
		return finalResponse(w, r)
	}
	if strings.HasPrefix(w.Action, v3) || w.Kind == "batch_final_pass" {
		return response(200, Object{"outcome": r.Outcome})
	}
	return status(200, r.Outcome, r.Reason)
}

func finalResponse(w Work, r Result) apix.Output {
	if r.Outcome == "account_pending_deletion" {
		return retry("persistence_fenced")
	}
	if w.Kind == "finalize" && r.Outcome != "deferred" {
		return status(200, "done", "")
	}
	return stopped(w, r.Outcome, "")
}
