package usagequotastore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Snapshot shares the user projection between chat admission (effective
// subscription) and cost attribution (stored subscription before promotions).
func (s *Store) Snapshot(ctx context.Context, c apix.Call, surface, _ string) (chatextras.Budget, error) {
	now := s.clock.Now().UTC()
	var user row
	var err error
	if surface == "web_search" {
		// Read the opt-in and subscription together under a deletion fence.
		err = s.docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
			_, e := tx.Get(nil, &user)
			return e
		})
	} else {
		_, err = s.docs.ReadTenantRoot(ctx, c, []string{"subscription", "stripe_renewal_state", "subscription_promo"}, &user)
	}
	if err != nil {
		return chatextras.Budget{}, err
	}
	plan, ok := asRow(user["subscription"])["plan"].(string)
	if !ok {
		plan = ""
	}
	plan = strings.TrimSpace(plan)
	switch plan {
	case "free":
		plan = "basic"
	case "pro":
		plan = "architect"
	}
	if _, known := catalog(plan); !known {
		plan = ""
	}
	b := chatextras.Budget{UsagePlan: plan}
	if surface == "web_search" {
		settings := asRow(user["assistant_settings"])
		b.WebEnabled = (settings != nil || user["assistant_settings"] == nil) && asRow(settings["web_search"])["enabled"] != false
	}
	if c.Tenant() == "omi-release-probe" {
		return b, nil
	}
	id, err := validPlan(user, now)
	if err != nil {
		return b, err
	}
	start := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
	next := start.AddDate(0, 1, 0)
	questions, cost, err := s.month(ctx, c, start, next)
	if (surface == "chat_agent" || surface == "web_search") && errors.Is(err, errMalformed) {
		// The desktop chat handler catches ValueError. Realtime does not.
		return chatextras.Budget{Denial: "invalid_counter"}, nil
	}
	if err != nil {
		return b, err
	}
	p, _ := catalog(id)
	limit := float64(p.limit)
	b.Plan, b.Name, b.ResetAt, b.Limit, b.Overage = id, p.display, next.Unix(), &limit, p.overage
	b.Unit, b.Used = "questions", float64(questions)
	if p.cents {
		b.Unit, b.Used, limit = "cost_usd", pyRound4(cost), limit/100
	}
	return b, nil
}
