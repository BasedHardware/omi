package chatextras

import (
	"context"
	"fmt"
	"math"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Budget is an authoritative billing snapshot for one surface and platform.
// Nil Limit is unlimited. A configured shared budget takes precedence over BYOK.
type Budget struct {
	WebEnabled                         bool
	UsagePlan, Plan, Name, Unit        string
	ResetAt                            int64
	ChatAtCap                          map[string]any
	FundedExhausted, RealtimeExhausted bool
	Used                               float64
	Limit                              *float64
	Overage, ValidatedBYOK, Shared     bool
	Denial                             string
}

// Billing resolves entitlements and usage, never provider credentials.
type Billing interface {
	Snapshot(context.Context, apix.Call, string, string) (Budget, error)
}

func (p Ports) budget(ctx context.Context, c apix.Call, surface, platform string) (Budget, apix.Output) {
	b, err := p.Billing.Snapshot(ctx, c, surface, platform)
	if err != nil {
		if surface == "desktop_realtime_turn" {
			return b, apix.Output{Status: 500, Reason: reasonDependency, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
		}
		b.Denial = "authorization_unavailable"
	}
	if b.Denial != "" {
		status := 402
		if b.Denial == "authorization_unavailable" {
			status = 503
		}
		return b, detail(status, object{"error": "plan_gated", "reason": b.Denial})
	}
	exempt := surface == "chat_agent" && b.ValidatedBYOK
	atLimit := b.Limit != nil && b.Used >= *b.Limit
	if b.Shared && atLimit {
		return b, detail(402, object{"error": "usage_budget_exhausted", "trigger": "usage_budget", "chat_at_cap": b.ChatAtCap})
	}
	if !b.Shared && !exempt {
		if b.FundedExhausted {
			return b, p.exhausted("chat_agent")
		}
		if atLimit && !b.Overage {
			return b, detail(402, object{"error": "quota_exceeded", "plan": b.Name, "plan_type": b.Plan, "unit": b.Unit, "used": apix.Float(math.RoundToEven(b.Used*10000) / 10000), "limit": apix.Float(*b.Limit), "reset_at": b.ResetAt})
		}
	}
	if surface == "desktop_chat_realtime" && b.RealtimeExhausted {
		return b, p.exhausted(surface)
	}
	return b, apix.Output{}
}

func nonretry(o apix.Output) apix.Output {
	if o.Header == nil {
		o.Header = map[string]string{}
	}
	o.Header["X-Omi-Retryable"] = "false"
	return o
}

func (p Ports) limit(ctx context.Context, c apix.Call, key string, n int64, window int, gate bool) apix.Output {
	count, ttl, err := p.Store.Hit(ctx, c, key, window)
	if err != nil {
		if gate {
			return nonretry(detail(503, object{"error": "gate_admission_denied"}))
		}
		return apix.Output{}
	}
	if ceiling := p.Limits[key]; ceiling > 0 {
		n = ceiling
	}
	if count <= n || (!gate && p.Shadow) {
		return apix.Output{}
	}
	retry := strconv.FormatInt(max(ttl, 0), 10)
	if gate {
		o := nonretry(detail(429, object{"error": "gate_budget_exhausted"}))
		o.Header["Retry-After"] = retry
		return o
	}
	o := detail(429, fmt.Sprintf("Rate limit exceeded. Try again in %ss.", retry))
	o.Header = map[string]string{"X-RateLimit-Limit": strconv.FormatInt(n, 10), "X-RateLimit-Remaining": "0", "Retry-After": retry}
	return o
}

func (p Ports) exhausted(feature string) apix.Output {
	now := p.Clock.Now().UTC()
	reset := time.Date(now.Year(), now.Month()+1, 1, 0, 0, 0, 0, time.UTC)
	return detail(402, object{"error": "usage_budget_exhausted", "trigger": "usage_budget", "feature": feature, "reset_at": reset.Unix(), "period_id": now.Format("2006-01"), "choices": []string{"on_device", "upgrade"}})
}
