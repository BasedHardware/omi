package payments

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func validReferralUID(uid string) bool {
	return len(uid) >= 1 && len(uid) <= 128 && strings.IndexFunc(uid, func(c rune) bool {
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9', c == ':', c == '_', c == '-':
			return false
		default:
			return true
		}
	}) == -1
}

func referralSignature(secret, value string) string {
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte("omi-desktop-referral:" + value))
	return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func (p Ports) referralBase() string {
	if p.Config.ReferralBase == "" {
		return "https://omi.me"
	}
	return p.Config.ReferralBase
}

func (p Ports) referralLink(ctx context.Context, call apix.Call, h headers) (map[string]string, error) {
	if err := p.checkBYOK(ctx, call, h); err != nil {
		return nil, err
	}
	uid, secret := call.Tenant(), p.Config.ReferralSecret
	if !validReferralUID(uid) || utf8.RuneCountInString(secret) < 32 {
		return nil, refusal(503, reasonReferral, "Referral links are temporarily unavailable")
	}
	signed := "ref1." + base64.RawURLEncoding.EncodeToString([]byte(uid))
	code := signed + "." + referralSignature(secret, signed)
	return map[string]string{"referral_url": strings.TrimRight(p.referralBase(), "/") + "/r/" + code}, nil
}

func decodeCode(in apix.Input) (string, *apix.Error) { return in.Path("code"), nil }

func (p Ports) captureReferral(_ context.Context, _ apix.Call, code string) (apix.Output, error) {
	if strings.HasPrefix(code, "ref2.") {
		detail := "campaign_disabled"
		if p.Config.ReferralCampaign {
			detail = "checkout_activation_required"
		}
		return apix.Output{}, refusal(503, reasonReferral, detail)
	}
	if !validCode(p.Config.ReferralSecret, code) {
		return apix.Output{}, refusal(404, reasonReferral, "Referral link not found")
	}
	environment := "prod"
	if isDevReferralBase(p.referralBase()) {
		environment = "dev"
	}
	return apix.Output{Status: 302, Raw: []byte{}, Header: map[string]string{
		"Location":   "https://app.omi.me/login?referral=" + code + "&environment=" + environment,
		"Set-Cookie": "omi_desktop_referral=" + code + "; HttpOnly; Max-Age=2592000; Path=/; SameSite=lax; Secure",
	}}, nil
}

// Only the configured public URL's hostname selects the development signup flow.
func isDevReferralBase(base string) bool {
	scheme, authority, ok := strings.Cut(base, "//")
	if !ok || (scheme != "" && !strings.EqualFold(scheme, "https:") && !strings.EqualFold(scheme, "http:")) {
		return false
	}
	if end := strings.IndexAny(authority, "/?#"); end >= 0 {
		authority = authority[:end]
	}
	host, _, _ := strings.Cut(authority[strings.LastIndexByte(authority, '@')+1:], ":")
	return strings.EqualFold(host, "api.omiapi.com")
}

func validCode(secret, code string) bool {
	prefix, payload, ok := strings.Cut(code, ".")
	if !ok || prefix != "ref1" || utf8.RuneCountInString(secret) < 32 {
		return false
	}
	encoded, sig, ok := strings.Cut(payload, ".")
	if !ok || !hmac.Equal([]byte(sig), []byte(referralSignature(secret, prefix+"."+encoded))) {
		return false
	}
	uid, err := base64.RawURLEncoding.DecodeString(encoded)
	return err == nil && validReferralUID(string(uid)) && base64.RawURLEncoding.EncodeToString(uid) == encoded
}
