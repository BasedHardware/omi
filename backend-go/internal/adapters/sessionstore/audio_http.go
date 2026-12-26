package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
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
		observed, err := rules.ObserveAccountPlan(user, now)
		plan = AudioPlan{Plan: observed.ID, PaidUntil: observed.PaidUntil, NewFree: observed.NewFree, Now: now, StorageOff: storageOff(user)}
		return err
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
			remaining, known, err := releasable(ctx, s.pool, a.Tenant(), plan)
			if err != nil {
				return err
			}
			// Without a current decision from the edge the figure would be Go's own
			// reservations alone, which ignore minutes used in Python: name the limit
			// and leave the remainder unknown. No limit would read as no monthly cap.
			if !known {
				v.Allowance.Limit = new(int64(userstail.FreeSeconds))
			} else if remaining < fundedSeconds/10 {
				showRemaining(&v, remaining)
			}
		}
		if held.Count > 0 {
			showHeld(&v, held, plan.Now)
		}
		return nil
	})
	return v, err
}

// showRemaining fills the finite allowance figures.
func showRemaining(v *userstail.Subscription, remaining float64) {
	v.SecondsUsed = userstail.FreeSeconds - int64(min(remaining, userstail.FreeSeconds))
	v.Allowance.Limit = new(int64(userstail.FreeSeconds))
	v.Allowance.Remaining = new(int64(remaining))
	if remaining < 1 {
		v.Allowance.Mode = "on_device"
		v.Allowance.Reason = "plan_allowance_exhausted"
	}
}

// showHeld fills the held audio and what the owner can do about it.
func showHeld(v *userstail.Subscription, held userstail.HeldAudio, now time.Time) {
	held.State = "paused"
	held.RetainLive = v.Allowance.Mode == "on_device"
	held.ResetAt = time.Date(now.Year(), now.Month()+1, 1, 0, 0, 0, 0, time.UTC).Unix()
	v.Held = &held
	v.Backlog = &userstail.Backlog{Count: held.Count, Seconds: held.Seconds, State: "waiting_choice"}
	if held.RetainLive {
		v.Backlog.State = "capped"
		v.Backlog.Exhausted = true
	}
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

// PaidReleaseRate paces ReleasePaid: seconds of held audio made claimable per
// wall-clock second, oldest first. Released chunks keep their intake priority
// and sort ahead of newer work, so the pace bounds the vendor share one
// release can take. Above real time (1), no chunk becomes claimable at an age
// beyond the oldest chunk's age at release, so pacing cannot carry a chunk past
// the staging deletion the oldest one beats.
const PaidReleaseRate = 4.0

// PaidRelease reports one ReleasePaid call. State "unpaid" means workerd does
// not see a paid plan and nothing was released or recorded.
type PaidRelease struct {
	State   string
	Chunks  int64
	Seconds float64
	// Reopened of the Chunks had expired. OverLimit more wait for another call.
	// Gone more had expired without a stored copy a worker will be able to read: it
	// was deleted, its age says it is about to be, or it is under a hold that is not ours. SentAgain more had expired and
	// the owner's other audio covers their time. NotConsidered more had expired and
	// this call did not look at them, nor does it ask for another. These are
	// counted only for a release under the edge's allowance decision. Unsealed more, of
	// older audio, stay closed: a conversation stores them without proof of its words.
	// Unproven more, of older audio, stay closed because their time is a guess, a receipt
	// is missing or a deletion may be theirs; their copy may be gone. AfterDeletion of them stay
	// closed because of a deletion. Only a dry run counts them.
	Reopened, OverLimit, Gone, SentAgain, NotConsidered, Unsealed, Unproven, AfterDeletion int64
	// StorageOff is an owner whose storage setting is off, the reason why ReleaseOlder released nothing.
	StorageOff bool
	// Recorded more were set aside: the owner's conversations already have
	// RecordedSeconds of them. LeftSeconds of them were in no conversation.
	Recorded                     int64
	RecordedSeconds, LeftSeconds float64
}

// ReleasePaid unparks a newly paid owner's held chunks through ProcessHeld's
// statement, paced at PaidReleaseRate. It reads the plan itself and never acts
// for an unpaid owner, so it cannot spend the free allowance. A repeated key
// returns its first state and releases nothing. A dry run reports the same
// answer and writes nothing.
//
// An owner who has switched storage off since still gets the audio they had sent transcribed (#30426).
//
// The edge's signed allowance decision, when it sent one, replaces the plan read
// here, and audio that expired while held is released too if Copies still finds it.
func (s *Store) ReleasePaid(ctx context.Context, uid, key string, claim *session.AllowanceClaim, dryRun bool) (PaidRelease, error) {
	return s.releasePaid(ctx, uid, key, claim, false, dryRun)
}

// ReleaseOlder is ReleasePaid that also releases older expired audio (expiredFence).
// Nothing calls it by itself: every such release names its owner. While the owner's storage is
// off it releases nothing, whether or not the notice of it arrived here. The state is then "none".
func (s *Store) ReleaseOlder(ctx context.Context, uid, key string, claim *session.AllowanceClaim, dryRun bool) (PaidRelease, error) {
	return s.releasePaid(ctx, uid, key, claim, true, dryRun)
}

var errNotCompared = errors.New("held audio could not be compared with the owner's recordings")

func (s *Store) releasePaid(ctx context.Context, uid, key string, claim *session.AllowanceClaim, older, dryRun bool) (PaidRelease, error) {
	out := PaidRelease{State: "unpaid"}
	err := s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		plan, err := s.Plans.read(ctx, a)
		if errors.Is(err, rules.ErrSubscription) {
			return nil
		}
		if err != nil {
			return err
		}
		if older && plan.StorageOff {
			out = PaidRelease{State: "none", StorageOff: true}
			return nil
		}
		if bindClaim(&plan, claim); plan.Claim != nil {
			out, err = s.releaseCovered(ctx, a, key, plan, older, dryRun)
			return err
		}
		if !plan.paid() {
			return nil
		}
		if _, out, err = s.processHeld(ctx, a, key, plan, releaseMode{Rate: PaidReleaseRate, DryRun: dryRun}); err != nil || out.State != "waiting_choice" {
			return err
		}
		if out.Recorded == 0 {
			return errNotCompared // the caller asks again with the same key
		}
		out.State = "capped" // like releaseCovered: over_limit asks for the rest
		return nil
	})
	return out, err
}
