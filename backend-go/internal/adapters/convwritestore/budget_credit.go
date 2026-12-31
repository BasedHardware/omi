package convwritestore

import (
	"cmp"
	"context"
	"math/big"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type balanceGrant struct {
	grantWindow
	id                        string
	baseline, allowance, left int64
}

func (g *balanceGrant) live(at int64) bool { return g.start <= at && at < g.end }

// grantDates validates all fields before optional values default to zero.
func grantValue(d row, key string) int64 {
	if n, ok := d[key].(int64); ok {
		return n
	}
	return 0
}

func retainedGrants(raw row, now int64) ([]*balanceGrant, bool) {
	var grants []*balanceGrant
	var earliest int64
	for id, v := range raw {
		d := obj(v)
		dates, ok := grantDates(d)
		if !ok || id == "" {
			return nil, false
		}
		grants = append(grants, &balanceGrant{dates, id, grantValue(d, "baseline_seconds"), grantValue(d, "allowance_seconds"), grantValue(d, "seconds")})
		if dates.end > now && (earliest == 0 || dates.start < earliest) {
			earliest = dates.start
		}
	}
	if earliest == 0 {
		return nil, true
	}
	floor := monthStart(time.Unix(earliest, 0).UTC()).Unix()
	grants = slices.DeleteFunc(grants, func(g *balanceGrant) bool { return g.end <= now && g.end <= floor })
	// Charge still-usable grants first, then by grant time and action id.
	slices.SortFunc(grants, func(a, b *balanceGrant) int {
		if a.live(now) != b.live(now) {
			if a.live(now) {
				return -1
			}
			return 1
		}
		return cmp.Or(cmp.Compare(a.start, b.start), cmp.Compare(a.id, b.id))
	})
	return grants, true
}

type creditPoint struct {
	when, level int64
	id          string
}

func chargeMonth(grants []*balanceGrant, month time.Time, used *big.Int, allowance int64) {
	start, end := month.Unix(), month.AddDate(0, 1, 0).Unix()
	var points []creditPoint
	for _, g := range grants {
		if g.start >= end || g.end <= start {
			continue
		}
		level := g.baseline
		if g.start < start {
			level = 0
		}
		points = append(points, creditPoint{max(start, g.start), level, g.id})
	}
	slices.SortFunc(points, func(a, b creditPoint) int { return cmp.Or(cmp.Compare(a.when, b.when), cmp.Compare(a.id, b.id)) })
	for i, p := range points {
		allowance = max(allowance, p.level)
		high := used
		if i+1 < len(points) && used.Cmp(big.NewInt(points[i+1].level)) > 0 {
			high = big.NewInt(points[i+1].level)
		}
		over := new(big.Int).Sub(high, big.NewInt(allowance))
		spend(grants, p.when, over)
	}
}

func spend(grants []*balanceGrant, when int64, over *big.Int) {
	for _, g := range grants {
		if over.Sign() <= 0 {
			break
		}
		if g.live(when) {
			take := g.left
			if over.IsInt64() {
				take = min(take, over.Int64())
			}
			g.left -= take
			over.Sub(over, big.NewInt(take))
		}
	}
}

type fundingRead struct {
	tx      docstore.TenantReadTx
	uid     string
	now     time.Time
	user    row
	enforce bool
}

func (b Budget) credit(ctx context.Context, r fundingRead, used *big.Int, limit int64) (bool, string, error) {
	const exhausted = "plan_allowance_exhausted"
	if !b.SupportCredit {
		return false, exhausted, nil
	}
	raw := obj(r.user["support_transcription_credit"])
	grants, valid := retainedGrants(raw, r.now.Unix())
	if r.enforce && (!valid || raw == nil && r.user["support_transcription_credit"] != nil) {
		return false, "allowance_unavailable", nil
	}
	for _, month := range creditMonths(raw, r.now) {
		past, err := b.monthlySeconds(ctx, r.tx, r.uid, month, time.Time{})
		if err != nil {
			return false, "allowance_unavailable", err
		}
		allowance := int64(1<<63 - 1)
		if r.enforce {
			allowance = limit
		}
		for _, g := range grants {
			if g.start < month.AddDate(0, 1, 0).Unix() && g.end > month.Unix() {
				allowance = min(allowance, g.allowance)
			}
		}
		chargeMonth(grants, month, past, allowance)
	}
	chargeMonth(grants, monthStart(r.now), used, limit)
	for _, g := range grants {
		if g.live(r.now.Unix()) && g.left > 0 {
			return true, "support_credit", nil
		}
	}
	return false, exhausted, nil
}
