package convwritestore

import (
	"errors"
	"math"
	"slices"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestMonthReadiness(t *testing.T) {
	month := time.Date(2024, 2, 29, 12, 0, 0, 0, time.UTC)
	stats := row{"transcription_seconds": int64(99)}
	days := row{"29": stats}
	data := row{"ready": true, "epoch": "v1", "schema_version": int64(1), "totals": stats, "days": days}
	if !readyMonth(data, "v1", month) || readyMonth(data, "v2", month) || readyMonth(data, "v1", month.AddDate(-1, 0, -1)) {
		t.Fatal("month readiness ignored calendar or epoch")
	}
	for _, v := range []any{true, nil, math.Inf(1), math.NaN(), "2"} {
		days["28"] = row{"speech_seconds": v}
		if readyMonth(data, "v1", month) {
			t.Fatalf("accepted day with %v", v)
		}
	}
	delete(days, "28")
	for _, v := range []any{int64(-1), float64(10)} {
		stats["transcription_seconds"] = v
		if !readyMonth(data, "v1", month) {
			t.Fatalf("would use hourly value for %v", v)
		}
		if _, err := projectedSeconds(data, month, time.Time{}); !errors.Is(err, convwrite.ErrRecovery) {
			t.Fatalf("accepted seconds %v", v)
		}
	}
}

func TestMonthCacheValidation(t *testing.T) {
	const hit = `{"generation":"g","payload":{"transcription_seconds":90000,"words_transcribed":0,"insights_gained":0,"memories_created":0,"speech_seconds":0}}`
	for _, bad := range []string{strings.Replace(hit, "g\"", "h\"", 1), strings.Replace(hit, "speech_seconds", "other", 1),
		strings.Replace(hit, "90000", "-1", 1), strings.Replace(hit, "90000", "true", 1), strings.Replace(hit, "90000", `90000,"go_published_seconds":null`, 1)} {
		if _, ok := cachedPayload("g", bad); ok {
			t.Fatalf("accepted cache entry %s", bad)
		}
	}
	if n, ok := cachedPayload("g", hit); !ok || n == nil || n.Int64() != 90000 {
		t.Fatal("cache miss")
	}
	if n, ok := cachedPayload("g", strings.Replace(hit, "90000", "0.0", 1)); !ok || n != nil {
		t.Fatal("expected unavailable allowance on a float hit")
	}
}

func TestCreditMonthWindow(t *testing.T) {
	now := time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC)
	grant := func(start, end int) row {
		return row{"seconds": int64(300), "granted_at": now.AddDate(0, 0, start).Unix(), "expires_at": now.AddDate(0, 0, end).Unix()}
	}
	raw := row{"expired": grant(-45, -5), "current": grant(-14, 5), "duplicate": grant(-10, 6), "old": grant(-90, -70)}
	want := []time.Time{monthStart(now).AddDate(0, -2, 0), monthStart(now).AddDate(0, -1, 0)}
	if got := creditMonths(raw, now); !slices.Equal(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
	raw["long"] = grant(-90, 1)
	if len(creditMonths(raw, now)) != 0 {
		t.Fatal("accepted malformed grants")
	}
}

type usageOwner struct{}

func (usageOwner) Tenant() string { return "owner" }
func (usageOwner) Err() error     { return nil }

func TestUsageReadFailure(t *testing.T) {
	fs := docstoretest.Open(t)
	now := time.Date(2026, 12, 1, 12, 0, 0, 0, time.UTC)
	ctx := t.Context()
	user := row{"subscription": row{"plan": "plus", "status": "active", "current_period_end": now.Add(time.Hour).Unix()}}
	for _, target := range []string{"monthly_usage_totals", "hourly_usage"} {
		t.Run(target, func(t *testing.T) {
			s := Polls{SubscriptionLaunch: now.AddDate(-1, 0, 0)}
			s.ConfigureUsage(`{"usage_month_total":100}`, "v1")
			docs := fs.Refusing(t, codes.Unavailable, target)
			s.Docs = docs
			err := docs.ReadTenant(ctx, usageOwner{}, func(tx docstore.TenantReadTx) error {
				return s.checkRecovery(ctx, tx, "owner", user, now)
			})
			// An unreadable total falls back to the hourly rows, here none: below the limit.
			if target == "monthly_usage_totals" && err != nil || target == "hourly_usage" && !errors.Is(err, convwrite.ErrRecovery) {
				t.Fatalf("read failure returned %v", err)
			}
		})
	}
}

func TestUsagePlaneEncoding(t *testing.T) {
	if got := cachePair("usage_month_cache", "a<雪🐝"); got != `["usage_month_cache","a<\u96ea\ud83d\udc1d"]` {
		t.Fatalf("cache key %q", got)
	}
}
