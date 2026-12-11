// Package entitlementstore reads billing state in the caller's fenced Firestore snapshot.
package entitlementstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	phone "github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PlanConfig selects the served campaign and legacy alias policy.
type PlanConfig struct {
	ReferralCampaign bool
	RetireProAlias   bool
}

// Plans implements the phone calls plan port.
type Plans struct {
	docs   *docstore.Store
	clock  clock.Clock
	config PlanConfig
}

// NewPlans binds plan resolution to Firestore and a request clock.
func NewPlans(docs *docstore.Store, clock clock.Clock, config PlanConfig) *Plans {
	return &Plans{docs: docs, clock: clock, config: config}
}

var _ phonecalls.Entitlements = (*Plans)(nil)

// Plan resolves the caller’s current phone profile without writing.
func (p *Plans) Plan(ctx context.Context, call apix.Call) (phone.Plan, error) {
	var result phone.Plan
	err := read(ctx, p.docs, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		var user map[string]any
		if _, err := tx.Get(owner, &user); err != nil {
			return err
		}
		sub, err := rules.ParseSubscription(user, p.config.RetireProAlias)
		if err != nil {
			return err
		}
		var grant any
		if p.config.ReferralCampaign {
			grant = user["referral_campaign_grant"]
		}
		plan, err := sub.ValidPlan(p.clock.Now(), grant)
		if err != nil {
			return err
		}
		result = phone.Plan{Profile: phone.Profile(rules.PhoneProfile(plan))}
		if result.Profile == phone.ProfileFree {
			calls, duration := int64(rules.FreeMonthlyCalls), int64(rules.FreeMaxDurationSeconds)
			result.Defaults.MonthlyCalls = &calls
			result.Defaults.MaxDurationSeconds = &duration
		}
		return nil
	})
	if err != nil {
		return phone.Plan{}, err
	}
	return result, nil
}

func read(ctx context.Context, docs *docstore.Store, call apix.Call, fn func(*docstore.Tx, docstore.Ref) error) error {
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	return docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		return fn(tx, ref)
	})
}
