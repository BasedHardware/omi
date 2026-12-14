package adminopstail

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) serve(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
	if q.auth == apix.AuthSupportCaller {
		return p.operator(ctx, c, q)
	}
	if q.name == "channel" {
		if !p.Config.DreamEnabled {
			return apix.Output{}, fault(404, "dream_disabled")
		}
		return apix.Output{Status: 204}, p.Store.Channel(ctx, c, q.channel, q.appBuild)
	}
	if q.name == "bundle" || q.name == "chunk" {
		return p.upload(ctx, c, q)
	}
	data, err := p.response(ctx, c, q)
	if err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Status: 200, Body: data}, nil
}

func (p Ports) response(ctx context.Context, c apix.Call, q request) (Object, error) {
	now := p.Clock.Now().UTC()
	switch q.name {
	case "health":
		sha := p.Config.ReleaseSHA
		if sha == "" {
			sha = "unknown"
		}
		return Object{"status": "ok", "service": "omi-support-api", "release_sha": sha}, nil
	case "resolve", "reset", "stage":
		return p.fair(ctx, c, q, now)
	case "feedback", "yesterday":
		if q.name == "yesterday" {
			q.date = now.Truncate(24*time.Hour).AddDate(0, 0, -1)
		}
		f, err := p.Jobs.Feedback(ctx, c, q.date)
		return Object{"date": f.Date, "total_negative": f.TotalNegative, "truncated": f.Truncated}, err
	case "report", "lifecycle":
		if err := p.Store.Check(ctx, c, q.UID, q.name == "lifecycle"); err != nil {
			return nil, err
		}
		if q.name == "report" {
			return p.Reports.NonActive(ctx, c, q.UID, q.run, q.sources)
		}
		if q.date.IsZero() {
			q.date = now
		}
		return p.lifecycle(ctx, c, Lifecycle{q.UID, q.run, q.date.UTC(), q.limit})
	case "prompts":
		docs, err := p.Store.Prompts(ctx, c)
		return Object{"prompts": prompts(docs, c.Tenant(), q.channel, q.build)}, err
	case "runs":
		if !p.Config.DreamEnabled {
			return nil, fault(404, "dream_report_disabled")
		}
		return p.Reports.OwnerRuns(ctx, c, q.limit)
	case "canary":
		return p.Jobs.Canary(ctx, c)
	case "dreamSweep":
		return p.drain(ctx, c, q.tick)
	case "reviewSweep":
		return p.Jobs.ReviewSweep(ctx, c)
	case "retry":
		return p.Jobs.Retry(ctx, c)
	case "submit":
		if age := now.Sub(q.submission.At); age < -5*time.Minute || age > 15*time.Minute {
			return nil, fault(409, "submission receipt is stale")
		}
		return p.Reports.Submit(ctx, c, q.submission)
	case "census", "explain":
		return p.ledger(ctx, c, q)
	}
	return nil, fault(403, "unsupported operation")
}

func (p Ports) ledger(ctx context.Context, c apix.Call, q request) (Object, error) {
	if q.name == "census" {
		result, err := p.Reports.Census(ctx, c, q.start, q.end)
		if err != nil {
			return nil, err
		}
		if result == nil {
			return nil, fault(503, "ledger schema mismatch; fail closed")
		}
		result["window"] = Object{"start": q.start, "end": q.end, "seconds": q.end - q.start}
		return result, nil
	}
	if err := p.Store.Check(ctx, c, q.UID, false); err != nil {
		return nil, err
	}
	row, err := p.Reports.Explain(ctx, c, q.UID, q.Conversation)
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, fault(404, "ledger row not found")
	}
	return row, nil
}

func (p Ports) lifecycle(ctx context.Context, c apix.Call, run Lifecycle) (Object, error) {
	r, err := p.Jobs.Lifecycle(ctx, c, run)
	if err != nil {
		return nil, err
	}
	if r.SkippedIDs == nil {
		r.SkippedIDs = []string{}
	}
	n := r.Created + r.Existing
	return Object{"uid": run.UID, "run_id": run.RunID, "evaluated_at": run.EvaluatedAt.Format("2006-01-02T15:04:05.999999-07:00"),
		"evaluated_count": n + r.Skipped, "created_count": r.Created, "existing_count": r.Existing, "skipped_count": r.Skipped,
		"transition_count": n, "skipped_memory_ids": r.SkippedIDs, "default_access_allowed": false, "archive_default_visible": false}, nil
}

func (p Ports) drain(ctx context.Context, c apix.Call, t Tick) (Object, error) {
	if t.Caller == "scheduler" && len(t.ScheduledAt) >= 16 && t.ScheduledAt[14:16] == "30" && p.Config.HalfHourDisabled {
		return Object{"skipped": "half_hour_disabled"}, nil
	}
	statuses, err := p.Jobs.Drain(ctx, c, t)
	if err != nil {
		return nil, err
	}
	counts := Object{}
	for _, key := range []string{"complete", "failed", "not_admitted", "deadline", "waiting"} {
		n := 0
		for _, s := range statuses {
			if s == key {
				n++
			}
		}
		counts[key] = n
	}
	return counts, nil
}

func (p Ports) fair(ctx context.Context, c apix.Call, q request, now time.Time) (Object, error) {
	actor := c.Principal().RateKey
	result := Object{"status": "updated", "stage": q.stage}
	fields := Object{"updated_at": now, "stage": q.stage}
	switch q.name {
	case "resolve":
		fields = Object{"resolved": true, "resolved_at": now, "resolved_by": actor, "admin_notes": q.notes}
		result = Object{"status": "resolved"}
	case "reset":
		fields = Object{"updated_at": now, "stage": "none", "violation_count_7d": 0, "violation_count_30d": 0, "last_violation_at": nil,
			"throttle_until": nil, "restrict_until": nil, "last_classifier_score": 0.0, "last_classifier_type": "none", "reset_by": actor, "reset_at": now}
		result = Object{"status": "reset"}
	case "stage":
		if q.stage == "none" {
			fields["throttle_until"], fields["restrict_until"] = nil, nil
		}
		if q.stage == "restrict" {
			fields["restrict_until"] = now.AddDate(0, 0, 30)
		}
		if p.Config.DecayEnabled {
			fields["stage_entered_at"], fields["warning_until"] = now, nil
			if q.stage == "warning" || q.stage == "throttle" {
				fields[q.stage+"_until"] = now.Add(p.Config.QuietPeriod)
			}
		}
	}
	return result, p.Store.FairUse(ctx, c, q.UID, q.event, fields)
}
