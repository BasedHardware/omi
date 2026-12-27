package convwritestore

import (
	"context"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Credit never pays for recovery. An unreadable month needed to compute
// its balance still makes the allowance unavailable rather than exhausted.
func (s *Polls) checkCreditMonths(ctx context.Context, tx docstore.TenantReadTx, uid string, user row, now time.Time) error {
	for _, month := range creditMonths(obj(user["support_transcription_credit"]), now) {
		if _, err := s.monthlySeconds(ctx, tx, uid, month, time.Time{}); err != nil {
			return err
		}
	}
	return nil
}

func monthStart(t time.Time) time.Time {
	return time.Date(t.Year(), t.Month(), 1, 0, 0, 0, 0, time.UTC)
}

type grantWindow struct{ start, end int64 }

// support_credit.parse_grants rejects the entire map on any malformed
// entry. after_plan treats that as no usable credit.
func grantDates(entry row) (grantWindow, bool) {
	seconds, hasSeconds := entry["seconds"].(int64)
	start, hasStart := entry["granted_at"].(int64)
	end, hasEnd := entry["expires_at"].(int64)
	if !hasSeconds || !hasStart || !hasEnd || seconds < 1 || start < 1 || end <= start || end-start > 90*86400 {
		return grantWindow{}, false
	}
	for _, field := range []string{"baseline_seconds", "allowance_seconds"} {
		if v, ok := entry[field]; ok {
			if n, integer := v.(int64); !integer || n < 0 {
				return grantWindow{}, false
			}
		}
	}
	return grantWindow{start, end}, true
}

// retained also includes expired grants overlapping the first live
// grant's month. remaining_by_grant reads each past month just once.
func creditMonths(raw row, now time.Time) []time.Time {
	var grants []grantWindow
	var first int64
	for id, v := range raw {
		g, ok := grantDates(obj(v))
		if id == "" || !ok {
			return nil
		}
		grants = append(grants, g)
		if g.end > now.Unix() && (first == 0 || g.start < first) {
			first = g.start
		}
	}
	if first == 0 {
		return nil
	}
	floor := monthStart(time.Unix(first, 0).UTC()).Unix()
	current := monthStart(now)
	var months []time.Time
	for _, g := range grants {
		if g.start >= current.Unix() || g.end <= floor && g.end <= now.Unix() {
			continue
		}
		for m := monthStart(time.Unix(g.start, 0).UTC()); m.Before(current) && m.Unix() < g.end; m = m.AddDate(0, 1, 0) {
			if !slices.Contains(months, m) {
				months = append(months, m)
			}
		}
	}
	slices.SortFunc(months, time.Time.Compare)
	return months
}
