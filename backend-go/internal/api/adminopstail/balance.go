package adminopstail

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) balance(ctx context.Context, c apix.Call, q request, record *Outcome) (Object, error) {
	now := p.Clock.Now().UTC()
	raw, found, err := p.Balance.Credit(ctx, c, q.UID)
	if err != nil {
		return nil, err
	}
	if !found {
		record.ErrorType = "CreditCommandError"
		return nil, fault(409, "account not found")
	}
	grants := creditView(raw, now)
	out := Object{"uid": q.UID, "switch_enabled": p.Config.CreditEnabled, "grants": grants}
	record.Summary = Object{"switch_enabled": p.Config.CreditEnabled, "grants": nil}
	if len(grants) == 0 || grants[0]["malformed"] == nil {
		record.Summary["grants"] = len(grants)
		allowance, readErr := p.allowance(ctx, c, q.UID, grants, now)
		if readErr != nil {
			record.ErrorType = "MalformedDocError"
			return nil, readErr
		}
		maps.Copy(out, allowance)
	}
	held, err := p.parked(ctx, c, q, record)
	if err != nil {
		return nil, err
	}
	maps.Copy(out, held)
	return out, nil
}

func (p Ports) parked(ctx context.Context, c apix.Call, q request, record *Outcome) (Object, error) {
	stage := p.Config.Stage
	if q.credit.Namespace != "batch_pipeline_"+stage {
		record.ErrorType = "CreditCommandError"
		return nil, fault(409, fmt.Sprintf("reading %s needs OMI_ENV_STAGE=%s (now %s)", q.credit.Namespace, strings.TrimPrefix(q.credit.Namespace, "batch_pipeline_"), cmp.Or(stage, "unset")))
	}
	return p.Balance.Parked(ctx, c, q.UID, stage)
}

func (p Ports) allowance(ctx context.Context, c apix.Call, uid string, grants []Object, now time.Time) (Object, error) {
	plan, err := p.Balance.ValidPlan(ctx, c, uid, now)
	if err != nil {
		return nil, err
	}
	out := Object{"plan": nil, "allowance_seconds": 0, "used_seconds": nil, "credit_usable_seconds": 0}
	if plan == "" {
		return out, nil
	}
	out["plan"] = plan
	used := new(int64)
	if start, parseErr := time.Parse(time.DateOnly, p.Config.LaunchDate); parseErr == nil && !now.Before(start) {
		used, err = p.Balance.Usage(ctx, c, uid, now, p.Config.LaunchDate)
		if err != nil {
			return nil, err
		}
	}
	out["used_seconds"] = used
	limit, finite := map[string]int64{"basic": 18000, "plus": 90000}[plan]
	if !finite {
		out["allowance_seconds"] = nil
		return out, nil
	}
	out["allowance_seconds"] = limit
	if used != nil && len(grants) > 0 {
		out["credit_usable_seconds"], err = p.usable(ctx, c, uid, grants, now, *used, limit)
	}
	return out, err
}

type grantBalance struct {
	id                                    string
	start, end, baseline, allowance, left int64
}

func (p Ports) usable(ctx context.Context, c apix.Call, uid string, grants []Object, now time.Time, used, limit int64) (int64, error) {
	balances := make([]grantBalance, len(grants))
	for i, row := range grants {
		balances[i] = grantBalance{text(row["action_id"]), grantNumber(row, "granted_at"), grantNumber(row, "expires_at"), grantNumber(row, "baseline_seconds"), grantNumber(row, "allowance_seconds"), grantNumber(row, "seconds")}
	}
	first := time.Unix(balances[0].start, 0).UTC()
	for month := time.Date(first.Year(), first.Month(), 1, 0, 0, 0, 0, time.UTC); !month.After(now); month = month.AddDate(0, 1, 0) {
		next := month.AddDate(0, 1, 0)
		live := liveGrants(balances, month, next)
		if len(live) == 0 {
			continue
		}
		if next.After(now) {
			charge(live, month.Unix(), now.Unix(), used, limit)
			continue
		}
		past, err := p.Balance.Usage(ctx, c, uid, month, "")
		if err != nil {
			return 0, err
		}
		if past == nil {
			return 0, errors.New("past month usage is untrusted")
		}
		allowance := live[0].allowance
		for _, b := range live {
			allowance = min(allowance, b.allowance)
		}
		charge(live, month.Unix(), now.Unix(), *past, allowance)
	}
	var total int64
	for _, b := range balances {
		if b.start <= now.Unix() && now.Unix() < b.end {
			total += b.left
		}
	}
	return total, nil
}

// Each baseline starts a new usage interval. Spend currently usable grants first.
func charge(live []*grantBalance, month, now, used, limit int64) {
	points := slices.Clone(live)
	slices.SortStableFunc(points, func(a, b *grantBalance) int {
		return cmp.Or(cmp.Compare(max(a.start, month), max(b.start, month)), strings.Compare(a.id, b.id))
	})
	available := func(b *grantBalance) bool { return b.start <= now && now < b.end }
	slices.SortStableFunc(live, func(a, b *grantBalance) int {
		if available(a) == available(b) {
			return cmp.Compare(a.start, b.start)
		}
		if available(a) {
			return -1
		}
		return 1
	})
	var level int64
	for i, b := range points {
		when := max(month, b.start)
		if b.start >= month {
			level = max(level, b.baseline)
		}
		high := used
		if i+1 < len(points) {
			high = 0
			if next := points[i+1]; next.start >= month {
				high = min(used, next.baseline)
			}
		}
		over := high - max(limit, level)
		spend(live, when, over)
	}
}

func liveGrants(balances []grantBalance, month, next time.Time) []*grantBalance {
	live := []*grantBalance{}
	for i, b := range balances {
		if b.start < next.Unix() && b.end > month.Unix() {
			live = append(live, &balances[i])
		}
	}
	return live
}

func spend(live []*grantBalance, when, over int64) {
	for _, g := range live {
		if over <= 0 {
			break
		}
		if g.start <= when && when < g.end {
			take := min(over, g.left)
			g.left -= take
			over -= take
		}
	}
}
