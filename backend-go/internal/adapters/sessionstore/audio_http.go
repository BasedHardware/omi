package sessionstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// PlanReader reads the owner's server-side subscription under the deletion
// fence. No upload field, first Go upload or monthly reset proves onboarding.
type PlanReader struct {
	Docs  *docstore.Store
	Clock clock.Clock
}

func (p *PlanReader) read(ctx context.Context, a queue.Admitting) (AudioPlan, error) {
	now := p.Clock.Now().UTC()
	var plan AudioPlan
	err := p.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		var user map[string]any
		found, err := tx.Get(nil, &user)
		if err != nil {
			return err
		}
		if !found {
			return rules.ErrSubscription
		}
		sub, err := rules.ParseSubscription(user, false)
		if err != nil {
			return err
		}
		id, err := sub.ValidPlan(now, nil)
		if err != nil {
			return err
		}
		plan = AudioPlan{Plan: id, Now: now}
		if id != "" && id != rules.Basic && sub.End != nil {
			plan.PaidUntil = *sub.End
		} else {
			plan.Plan = rules.Basic
			plan.NewFree = user["new_free_transcription_grant"] == true
		}
		return nil
	})
	return plan, err
}

// Subscription is the dark session billing projection. The clock below
// advertises quota renewal only. Reading it cannot initiate processing.
func (s *Store) Subscription(ctx context.Context, c apix.Call, _ userstail.Client) (userstail.Subscription, error) {
	var v userstail.Subscription
	err := s.queue.Tenant(ctx, c.Tenant(), func(sc *queue.Scope) error {
		a := sc.Admitting()
		plan, err := s.Plans.read(ctx, a)
		if err != nil {
			return err
		}
		held, err := s.HeldAudio(ctx, a)
		if err != nil {
			return err
		}
		v.Plan = map[string]any{"plan": plan.Plan, "limits": map[string]any{}}
		v.Allowance = &userstail.Allowance{Mode: "managed"}
		if !plan.paid() {
			remaining, err := available(ctx, s.pool, a.Tenant(), plan, false)
			if err != nil {
				return err
			}
			v.SecondsUsed = userstail.FreeSeconds - int64(remaining)
			v.Allowance.Limit = new(int64(userstail.FreeSeconds))
			v.Allowance.Remaining = new(int64(remaining))
			if remaining < 1 {
				v.Allowance.Mode = "on_device"
				v.Allowance.Reason = "plan_allowance_exhausted"
			}
		}
		if held.Count > 0 {
			held.State = "paused"
			held.RetainLive = v.Allowance.Mode == "on_device"
			held.ResetAt = time.Date(plan.Now.Year(), plan.Now.Month()+1, 1, 0, 0, 0, 0, time.UTC).Unix()
			v.Held = &held
			v.Backlog = &userstail.Backlog{Count: held.Count, Seconds: held.Seconds, State: "waiting_choice"}
			if held.RetainLive {
				v.Backlog.State = "capped"
				v.Backlog.Exhausted = true
			}
		}
		return nil
	})
	return v, err
}

// Process is the only HTTP call that can unpark existing chunks.
func (s *Store) Process(ctx context.Context, c apix.Call, key string) (*userstail.Backlog, error) {
	var out userstail.Backlog
	err := s.queue.Tenant(ctx, c.Tenant(), func(sc *queue.Scope) error {
		a := sc.Admitting()
		plan, err := s.Plans.read(ctx, a)
		if err != nil {
			return err
		}
		out, err = s.ProcessHeld(ctx, a, key, plan)
		return err
	})
	return &out, err
}
