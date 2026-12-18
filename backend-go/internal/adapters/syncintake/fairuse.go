package syncintake

import (
	"context"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Speech holds rolling daily, three-day and weekly speech milliseconds.
type Speech struct{ Day, ThreeDays, Week int64 }

func restriction(state row) time.Time {
	if state["stage"] != "restrict" {
		return time.Time{}
	}
	switch v := state["restrict_until"].(type) {
	case time.Time:
		return v
	case string:
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05", "2006-01-02 15:04:05Z07:00", "2006-01-02 15:04:05"} {
			if until, err := time.Parse(layout, v); err == nil {
				return until
			}
		}
	}
	// Older malformed restrictions expire, as in normalize_expired_restriction_state.
	return time.Time{}
}

func (s *Store) checkSpeech(ctx context.Context, c apix.Call, now time.Time, auth authority, p *api.Admission) error {
	active := !auth.restrictUntil.Before(now)
	if !active && s.DailyLimit <= 0 {
		return nil
	}
	usage, err := s.Usage(ctx, c, now)
	if err != nil {
		return api.ErrUnavailable
	}
	caps := s.Metered
	if auth.unlimited {
		caps = s.Unlimited
	}
	switch {
	case active && (usage.Day > caps.Day || usage.ThreeDays > caps.ThreeDays || usage.Week > caps.Week):
		p.Restricted = true
		p.RetrySeconds = max(1, int(auth.restrictUntil.Sub(now).Seconds()))
	case s.DailyLimit > 0 && usage.Day >= s.DailyLimit.Milliseconds():
		p.Restricted = true
		p.RetrySeconds = max(1, int(now.UTC().Truncate(24*time.Hour).Add(24*time.Hour).Sub(now).Seconds()))
	}
	return nil
}
