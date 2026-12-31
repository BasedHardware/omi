package convwritestore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"math/big"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Budget uses the existing monthly usage reader without provisioning a plan.
type Budget struct {
	*Polls
	Stage, Fallback   string
	Enabled           bool
	DeepgramStreaming bool
	Admission         func(context.Context, apix.Call) (enforce, percent bool)
}

func cohort(uid, raw string) bool {
	if strings.EqualFold(strings.TrimSpace(raw), "all") {
		return true
	}
	named, pct := false, -1
	for token := range strings.SplitSeq(raw, ",") {
		k, v, _ := strings.Cut(token, ":")
		v = strings.TrimSpace(v)
		switch strings.ToLower(strings.TrimSpace(k)) {
		case "uid":
			if v == "" || len(v) > 256 || strings.Contains(v, "/") || strings.HasPrefix(v, "_ramp") {
				return false
			}
			named = named || v == uid
		case "pct":
			n, err := strconv.Atoi(v)
			if err != nil || pct >= 0 || n > 100 || strings.Trim(v, "0123456789") != "" {
				return false
			}
			pct = n
		default:
			return false
		}
	}
	h := sha256.Sum256([]byte("free-tier-cohort:" + uid))
	return named || int(binary.BigEndian.Uint32(h[:4])%100) < pct
}

// Admitted uses the fallback only after a confirmed document miss.
func (b Budget) Admitted(ctx context.Context, c apix.Call) (bool, error) {
	if !b.Enabled || !slices.Contains([]string{"prod", "dev", "local", "offline"}, b.Stage) {
		return false, nil
	}
	ref, err := docstore.Doc("rollout_cohorts", "held-content")
	if err != nil {
		return false, err
	}
	var d row
	err = b.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		d = nil
		found, e := tx.Get(ref, &d)
		if e == nil && !found {
			d = row{"environment": b.Stage, "tokens": b.Fallback}
		}
		return e
	})
	tokens, valid := d["tokens"].(string)
	return valid && err == nil && d["environment"] == b.Stage && cohort(c.Tenant(), tokens), nil
}

// Allowance resolves funding before exposing the monthly choice.
func (b Budget) Allowance(ctx context.Context, c apix.Call, _ string) (bool, string, error) {
	now, uid := b.Clock.Now().UTC(), c.Tenant()
	if b.Reviewers[uid] || uid == "omi-release-probe" {
		return true, "", nil
	}
	var enforce, percent bool
	if b.Admission != nil {
		enforce, percent = b.Admission(ctx, c)
	}
	validated := slices.Contains(c.Principal().Keys, "deepgram")
	var managed bool
	var reason string
	err := b.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		managed, reason = false, ""
		var u row
		found, err := tx.Get(nil, &u)
		if err != nil {
			return err
		}
		if !found {
			// EffectiveSubscription defaults an absent subscription to active basic.
			u = row{}
		}
		if validated && b.byok(u, now) {
			managed, reason = true, "byok"
			return nil
		}
		r := fundingRead{tx, uid, now, u, enforce}
		managed, reason, err = b.funding(ctx, r, percent)
		// A failed funding lookup is transient and must never prompt a choice.
		if err != nil {
			managed, reason = false, "allowance_unavailable"
		}
		return nil
	})
	if err != nil {
		managed, reason = false, "allowance_unavailable"
	}
	return managed, reason, nil
}

func (r fundingRead) plan() (string, error) {
	sub, err := rules.EffectiveSubscription(r.user, r.now, false)
	if err != nil {
		return "", err
	}
	plan, err := sub.ValidPlan(r.now, nil)
	if err == nil && r.enforce && plan == rules.Basic && sub.Plan != rules.Basic && sub.Active && !sub.CancelAtPeriodEnd && (sub.End == nil || r.now.Unix()-*sub.End < 86400) {
		return sub.Plan, nil
	}
	return plan, err
}

func (b Budget) funding(ctx context.Context, r fundingRead, percent bool) (bool, string, error) {
	plan, err := r.plan()
	if err != nil || plan == "" {
		return false, "subscription_inactive", err
	}
	if rules.UnlimitedTranscription(plan) {
		return true, "", nil
	}
	limit := int64(userstail.FreeSeconds)
	if plan == "plus" {
		limit = rules.PlusTranscriptionSeconds
	}
	if r.enforce && plan == rules.Basic {
		paired, e := r.pairing()
		if e != nil {
			return false, "allowance_unavailable", e
		}
		if paired {
			return true, "first_pairing_window", nil
		}
		if live, valid := r.grace(); !valid {
			return false, "allowance_unavailable", nil
		} else if live {
			return true, "declined_trial_grace", nil
		}
		limit = 0
	}
	return b.finite(ctx, r, limit, percent && plan == rules.Basic)
}

func (b Budget) finite(ctx context.Context, r fundingRead, limit int64, percent bool) (bool, string, error) {
	if limit == 0 && (!b.SupportCredit || r.user["support_transcription_credit"] == nil) {
		// cloud_admission.RefuseReason.UNENTITLED has this wire value.
		return false, "plan_allowance_exhausted", nil
	}
	used := new(big.Int)
	if !b.SubscriptionLaunch.IsZero() && !r.now.Before(b.SubscriptionLaunch) {
		var err error
		used, err = b.monthlySeconds(ctx, r.tx, r.uid, r.now, b.SubscriptionLaunch)
		if err != nil {
			return false, "allowance_unavailable", err
		}
	}
	if used.Cmp(big.NewInt(limit)) < 0 {
		return true, "", nil
	}
	managed, reason, err := b.credit(ctx, r, used, limit)
	if percent && !managed && reason == "plan_allowance_exhausted" {
		paired, e := r.pairing()
		if e != nil {
			return false, "allowance_unavailable", e
		}
		if paired {
			return true, "first_pairing_window", nil
		}
	}
	return managed, reason, err
}
