package adminopstailstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ValidPlan observes the stored subscription without provisioning one.
func (s Store) ValidPlan(ctx context.Context, c apix.Call, uid string, now time.Time) (string, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return "", docstore.ErrOwnerMismatch
	}
	var user map[string]any
	_, err := s.DB.ReadTenantRoot(ctx, target{uid, c}, []string{"subscription", "subscription_promo", "stripe_renewal_state"}, &user)
	if err != nil {
		return "", err
	}
	sub, err := rules.ParseSubscription(user, false)
	if err != nil {
		return "", err
	}
	return sub.ValidPlan(now, user["subscription_promo"])
}

// Usage sums integer transcription seconds. Fractional or negative totals are untrusted.
func (s Store) Usage(ctx context.Context, c apix.Call, uid string, month time.Time, since string) (*int64, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return nil, docstore.ErrOwnerMismatch
	}
	q := docstore.Stream{Collection: "hourly_usage", Fields: []string{"transcription_seconds", "month"}, Filters: []docstore.Filter{
		{Field: "year", Operator: "==", Value: month.Year()}, {Field: "month", Operator: "==", Value: int(month.Month())},
	}}
	if since != "" {
		q.Filters = append(q.Filters, docstore.Filter{Field: "id", Operator: ">=", Value: since + "-00"})
	}
	var total *int64
	err := s.DB.ReadTenant(ctx, target{uid, c}, func(tx docstore.TenantReadTx) error {
		total = new(int64)
		return tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
			v, exists := row.Fields["transcription_seconds"]
			if !exists {
				return false, nil
			}
			n, ok := v.(int64)
			if !ok {
				total = nil
				return true, nil
			}
			*total += n
			return false, nil
		})
	})
	if total != nil && *total < 0 {
		total = nil
	}
	return total, err
}

// Parked counts the owner's allowance-held segments with the worker's cursor.
func (s Store) Parked(ctx context.Context, c apix.Call, uid, stage string) (map[string]any, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return nil, docstore.ErrOwnerMismatch
	}
	count := 0
	var seconds, capture float64
	var after string
	for count < 20000 {
		rows, err := s.DB.HeldManifest(ctx, target{uid, c}, stage, 100, capture, after)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if row.Path == "" {
				return nil, errors.New("invalid parked segment")
			}
			count++
			seconds += numeric(row.Fields["duration_seconds"])
			after = row.Path
			capture = numeric(row.Fields["capture_at"])
		}
		if len(rows) < 100 {
			break
		}
	}
	return map[string]any{"held_units": count, "held_seconds": int64(seconds), "held_scan_truncated": count >= 20000}, nil
}

func numeric(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int64:
		return float64(n)
	default:
		return 0
	}
}
