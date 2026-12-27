package convwritestore

import (
	"math/big"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PaidLockRecovery.eligible asks only about plan funding. It disables BYOK
// and excludes the support-credit reason even when that credit funds audio.
func (s *Polls) checkRecovery(tx docstore.TenantReadTx, uid string, user row, now time.Time) error {
	sub, err := rules.EffectiveSubscription(user, now, false)
	if err != nil {
		return convwrite.ErrRecovery
	}
	if !sub.Active {
		return convwrite.ErrLocked
	}
	plan, err := sub.ValidPlan(now, nil)
	if err != nil {
		return convwrite.ErrRecovery
	}
	if plan == "" || plan == rules.Basic {
		return convwrite.ErrLocked
	}
	if rules.UnlimitedTranscription(plan) {
		return nil
	}
	if plan != "plus" {
		return convwrite.ErrRecovery
	}
	if s.LaunchRequired != nil && s.LaunchRequired(uid) {
		return convwrite.ErrRecovery
	}
	// get_monthly_usage_for_subscription returns {} before launch.
	if s.SubscriptionLaunch.IsZero() || now.Before(s.SubscriptionLaunch) {
		return nil
	}
	used, err := monthlySeconds(tx, now.UTC(), s.SubscriptionLaunch)
	if err != nil {
		if s.RefusePaidLock != nil {
			s.RefusePaidLock()
		}
		return convwrite.ErrRecovery
	}
	if used.Cmp(big.NewInt(rules.PlusTranscriptionSeconds)) >= 0 {
		return convwrite.ErrLocked
	}
	return nil
}

// get_monthly_usage_stats_since uses UTC and the launch day, even for
// subscriptions that started mid-month. The Go publication count does not
// affect recovery. Its omitted lookup covers a final empty cursor page.
func monthlySeconds(tx docstore.TenantReadTx, now, launch time.Time) (*big.Int, error) {
	scan := docstore.GroupScan{
		Collection: "hourly_usage", Limit: 501,
		Filters: []docstore.Filter{
			{Field: "year", Operator: "==", Value: now.Year()},
			{Field: "month", Operator: "==", Value: int(now.Month())},
			{Field: "id", Operator: ">=", Value: launch.Format(time.DateOnly) + "-00"},
		},
		Orders: []docstore.ScanOrder{{Field: "id"}},
		Fields: []string{"id", "transcription_seconds", "words_transcribed", "insights_gained", "memories_created", "speech_seconds"},
	}
	used := new(big.Int)
	for {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		for _, r := range rows {
			if !addUsage(used, r.Fields) {
				return nil, convwrite.ErrRecovery
			}
		}
		if len(rows) < scan.Limit {
			if used.Sign() < 0 {
				return nil, convwrite.ErrRecovery
			}
			return used, nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, err
		}
	}
}

// Python adds all five counters before validating the final seconds.
// bool adds as an integer, a float makes the sum a float, and missing
// fields default to zero. Negative corrections may cancel earlier usage.
func addUsage(used *big.Int, fields row) bool {
	for _, key := range []string{"words_transcribed", "insights_gained", "memories_created", "speech_seconds"} {
		if v, ok := fields[key]; ok {
			switch v.(type) {
			case int64, float64, bool:
			default:
				return false
			}
		}
	}
	v, ok := fields["transcription_seconds"]
	if !ok {
		return true
	}
	switch n := v.(type) {
	case int64:
		used.Add(used, big.NewInt(n))
	case bool:
		if n {
			used.Add(used, big.NewInt(1))
		}
	default:
		return false
	}
	return true
}
