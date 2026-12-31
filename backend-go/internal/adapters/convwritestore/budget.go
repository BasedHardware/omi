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
	Enabled         bool
	Stage, Fallback string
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

// Admitted falls back only on a confirmed miss.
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

// Allowance withholds a choice when a credit could still fund transcription.
func (b Budget) Allowance(ctx context.Context, c apix.Call, _ string) (bool, string, error) {
	now := b.Clock.Now().UTC()
	uid := c.Tenant()
	managed, reason := false, ""
	err := b.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		managed, reason = false, ""
		var u row
		found, e := tx.Get(nil, &u)
		if e != nil || !found {
			return e
		}
		sub, e := rules.EffectiveSubscription(u, now, false)
		if e != nil || !sub.Active {
			return e
		}
		plan, e := sub.ValidPlan(now, nil)
		if e != nil || plan == "" {
			return e
		}
		if rules.UnlimitedTranscription(plan) || b.SubscriptionLaunch.IsZero() || now.Before(b.SubscriptionLaunch) || b.Reviewers[uid] {
			managed = true
			return nil
		}
		limit := int64(userstail.FreeSeconds)
		if plan == "plus" {
			limit = rules.PlusTranscriptionSeconds
		}
		used, e := b.monthlySeconds(ctx, tx, uid, now, b.SubscriptionLaunch)
		if e != nil {
			return e
		}
		managed = used.Cmp(big.NewInt(limit)) < 0
		if !managed && !b.hasCredit(u, now.Unix()) {
			reason = "plan_allowance_exhausted"
		}
		return nil
	})
	return managed, reason, err
}

func (b Budget) hasCredit(u row, now int64) bool {
	if b.SupportCredit {
		for _, v := range obj(u["support_transcription_credit"]) {
			if g, ok := grantDates(obj(v)); ok && g.start <= now && now < g.end {
				return true
			}
		}
	}
	return false
}
