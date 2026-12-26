package paymentstail

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"regexp"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func referralCode(in apix.Input) (string, error) {
	fields, err := body(in, false)
	if err != nil {
		return "", err
	}
	return text(fields, "code", 0, 0)
}

func (p Ports) referrer(code string) string {
	parts := strings.Split(code, ".")
	if len(parts) != 3 || parts[0] != "ref1" || len(p.ReferralSecret) < 32 {
		return ""
	}
	mac := hmac.New(sha256.New, []byte(p.ReferralSecret))
	mac.Write([]byte("omi-desktop-referral:ref1." + parts[1]))
	if !hmac.Equal([]byte(parts[2]), []byte(base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))) {
		return ""
	}
	uid, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil || !regexp.MustCompile("^[A-Za-z0-9:_-]{1,128}$").Match(uid) {
		return ""
	}
	return string(uid)
}

func (p Ports) referral(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	value, err := referralCode(in)
	if err != nil {
		return output{}, err
	}
	uid := p.referrer(value)
	if uid == "" {
		return output{}, fail(404, "Referral link not found")
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	var granted bool
	if a.Flags.NewAccount && uid != c.Tenant() {
		granted, err = p.Store.Refer(ctx, c, p.Clock.Now(), uid)
	}
	return result(object{"claimed": granted, "trial_days": 30}, err)
}

func (p Ports) campaignID() string {
	if p.CampaignID == "" {
		return "omi_pocket_match_v1"
	}
	return p.CampaignID
}

func readiness(f Flags) string {
	if !f.Campaign {
		return "campaign_disabled"
	}
	if !f.Ready {
		return "checkout_activation_required"
	}
	return ""
}

func (p Ports) campaignView(ctx context.Context, c apix.Call, in apix.Input, claim bool) (output, error) {
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	reason := readiness(a.Flags)
	preview := reason != "" && (a.Flags.Preview || strings.EqualFold(strings.TrimSpace(in.Header("X-Omi-App-Channel")), "beta"))
	if reason != "" && !preview {
		return ok(Snapshot{ID: p.campaignID(), Status: "disabled", Reason: &reason})
	}
	if p.Campaign == nil {
		return output{}, fail(503, "checkout_activation_required")
	}
	if claim && !preview {
		s, e := p.Campaign.Claim(ctx, c, c.Operation("campaign_claim"))
		if s.Reason != nil && *s.Reason == "pending_paid_subscription" {
			s.Status = *s.Reason
		}
		return result(s, e)
	}
	return result(p.Campaign.Snapshot(ctx, c, preview))
}

func (p Ports) snapshot(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	return p.campaignView(ctx, c, in, false)
}

func (p Ports) claim(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	return p.campaignView(ctx, c, in, true)
}

func (p Ports) attribute(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	value, err := referralCode(in)
	if err != nil {
		return output{}, err
	}
	a, err := p.account(ctx, c, in)
	if err != nil {
		return result(nil, err)
	}
	if reason := readiness(a.Flags); reason != "" {
		return output{}, fail(503, reason)
	}
	if p.Campaign == nil {
		return output{}, fail(503, "checkout_activation_required")
	}
	url, err := p.Campaign.Attribute(ctx, c, digest(c.Tenant(), p.campaignID(), value), value)
	return result(object{"campaign_id": p.campaignID(), "state": "attributed", "checkout_url": url, "discount_percent": 10}, err)
}
