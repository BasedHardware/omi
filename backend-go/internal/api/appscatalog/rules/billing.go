package rules

import (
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

// PaymentLink is the link a detail response carries: none for a Play client, otherwise the
// stored link with the viewer as client reference.
func PaymentLink(stored *string, hidden bool, viewer string) *string {
	if stored == nil || *stored == "" {
		return stored
	}
	if hidden {
		return nil
	}
	link := *stored + "?client_reference_id=uid_" + viewer
	return &link
}
