package rules

import (
	"fmt"
	"strconv"
	"strings"
)

// PlayFacts are what decides whether a client buys through Google Play Billing.
type PlayFacts struct {
	// Platform and Build are the X-App-Platform and X-App-Build request headers.
	Platform, Build string
	// MinBuild is the first Android version code with the Play code; zero means none
	// qualifies.
	MinBuild int
	// ModePlay is true when every Android purchase starts through Play.
	ModePlay bool
	// AccountKeySet is true when the secret that binds a purchase to an account exists.
	AccountKeySet bool
	// InCohort is true when the viewer is admitted to the Play cohort.
	InCohort bool
}

// maxBuildDigits bounds an Android version code.
const maxBuildDigits = 9

// BuildNumber parses a version code: ASCII digits only, at most nine. ok is false otherwise.
func BuildNumber(raw string) (build int, ok bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" || len(raw) > maxBuildDigits {
		return 0, false
	}
	for _, r := range raw {
		if r < '0' || r > '9' {
			return 0, false
		}
	}
	build, err := strconv.Atoi(raw)
	return build, err == nil
}

// HidesPaymentLinks reports whether an app response for this client must carry no Stripe
// payment link: an Android build at or above the minimum, with the account key present,
// when Play is the mode or the viewer is in the cohort.
func HidesPaymentLinks(f PlayFacts) bool {
	if strings.ToLower(strings.TrimSpace(f.Platform)) != "android" || !f.AccountKeySet {
		return false
	}
	build, ok := BuildNumber(f.Build)
	if f.MinBuild <= 0 || !ok || build < f.MinBuild {
		return false
	}
	return f.ModePlay || f.InCohort
}

// PaymentLink is the link a v1 response carries: none for a Play client, otherwise the
// stored link with the viewer as client reference.
func PaymentLink(stored *string, hidden bool, viewer string) *string {
	if stored == nil || *stored == "" {
		return stored
	}
	if hidden {
		return nil
	}
	if viewer == "" {
		return stored
	}
	base, fragment, hasFragment := strings.Cut(*stored, "#")
	_, query, hasQuery := strings.Cut(base, "?")
	for field := range strings.SplitSeq(query, "&") {
		key, _, _ := strings.Cut(field, "=")
		if key == "client_reference_id" {
			return stored
		}
	}
	if !hasQuery {
		base += "?"
	} else if query != "" {
		base += "&"
	}
	link := base + "client_reference_id=uid_" + queryValue(viewer)
	if hasFragment {
		link += "#" + fragment
	}
	return &link
}

func queryValue(value string) string {
	var b strings.Builder
	for i := range len(value) {
		c := value[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9', strings.IndexByte("-._~", c) >= 0:
			b.WriteByte(c)
		case c == ' ':
			b.WriteByte('+')
		default:
			fmt.Fprintf(&b, "%%%02X", c)
		}
	}
	return b.String()
}
