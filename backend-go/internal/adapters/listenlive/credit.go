package listenlive

import (
	"cmp"
	"math"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type grant struct {
	id                                     string
	from, until, baseline, allowance, left int64
}

func (g *grant) active(at int64) bool { return g.from <= at && at < g.until }

func creditNumber(d row, key string) int64 {
	v, exists := d[key]
	if !exists {
		return 0
	}
	n, ok := v.(int64)
	if !ok || n < 0 {
		return -1
	}
	return n
}

func grantsAt(raw any, now int64) []*grant {
	entries, ok := raw.(row)
	if !ok {
		return nil
	}
	var grants []*grant
	first := now
	hasLive := false
	for id, value := range entries {
		d, valid := value.(row)
		if !valid || id == "" {
			return nil
		}
		g := &grant{id: id, from: creditNumber(d, "granted_at"), until: creditNumber(d, "expires_at"), baseline: creditNumber(d, "baseline_seconds"),
			allowance: creditNumber(d, "allowance_seconds"), left: creditNumber(d, "seconds")}
		if g.from < 1 || g.until <= g.from || g.until-g.from > 90*86400 || g.baseline < 0 || g.allowance < 0 || g.left < 1 {
			return nil
		}
		if g.active(now) {
			first = min(first, g.from)
			hasLive = true
		}
		grants = append(grants, g)
	}
	if !hasLive {
		return nil
	}
	floor := monthStart(time.Unix(first, 0).UTC()).Unix()
	return slices.DeleteFunc(grants, func(g *grant) bool { return g.until <= floor })
}

func monthStart(t time.Time) time.Time {
	return time.Date(t.Year(), t.Month(), 1, 0, 0, 0, 0, time.UTC)
}

// Usage before a grant's baseline cannot spend it. Carried balances are
// charged again only for the overage in each subsequent UTC month.
func applyCredit(grants []*grant, start, now, used, limit int64) {
	slices.SortFunc(grants, func(a, b *grant) int {
		return cmp.Or(cmp.Compare(max(start, a.from), max(start, b.from)), cmp.Compare(a.id, b.id))
	})
	ordered := spendingOrder(grants, now)
	level := limit
	for i, g := range grants {
		if g.from >= start {
			level = max(level, g.baseline)
		}
		high := used
		if i+1 < len(grants) {
			next := grants[i+1]
			if next.from < start {
				continue
			}
			high = min(high, next.baseline)
		}
		over := high - level
		for _, credit := range ordered {
			if over <= 0 {
				break
			}
			if credit.active(max(g.from, start)) {
				take := min(over, credit.left)
				over -= take
				credit.left -= take
			}
		}
	}
}

func supportAccess(tx docstore.TenantReadTx, raw any, now time.Time, used, limit int64) (bool, error) {
	grants := grantsAt(raw, now.Unix())
	if len(grants) == 0 {
		return false, nil
	}
	current := monthStart(now)
	// Only grants overlapping a live grant's months survive grantsAt.
	first := current
	for _, g := range grants {
		if g.from < first.Unix() {
			first = monthStart(time.Unix(g.from, 0).UTC())
		}
	}
	for month := first; !month.After(current); month = month.AddDate(0, 1, 0) {
		var live []*grant
		allowance := int64(math.MaxInt64)
		for _, g := range grants {
			if g.from < month.AddDate(0, 1, 0).Unix() && g.until > month.Unix() {
				live = append(live, g)
				allowance = min(allowance, g.allowance)
			}
		}
		if len(live) == 0 {
			continue
		}
		seconds := used
		if month.Equal(current) {
			allowance = limit
		} else {
			past, err := monthlyUsage(tx, month, false)
			if err != nil {
				return false, err
			}
			seconds = past
		}
		applyCredit(live, month.Unix(), now.Unix(), seconds, allowance)
	}
	return slices.ContainsFunc(grants, func(g *grant) bool { return g.active(now.Unix()) && g.left > 0 }), nil
}

func spendingOrder(grants []*grant, now int64) []*grant {
	ordered := slices.Clone(grants)
	slices.SortFunc(ordered, func(a, b *grant) int {
		if a.active(now) != b.active(now) {
			if a.active(now) {
				return -1
			}
			return 1
		}
		return cmp.Or(cmp.Compare(a.from, b.from), cmp.Compare(a.id, b.id))
	})
	return ordered
}
