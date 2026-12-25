package authsession

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	detailStoreDown      = "Sign-in is temporarily unavailable"
	detailSessionUnknown = "Invalid auth session"
	detailCodeUnknown    = "Invalid or expired code"
	detailTokenFailed    = "Failed to generate authentication token"
	detailInternal       = "Internal Server Error"
)

func refuse(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

// storeDown is the answer when Redis did not answer: 503, and nothing further is done.
func storeDown() *apix.Error {
	return &apix.Error{
		Status: 503, Reason: ReasonStoreUnavailable, Detail: detailStoreDown,
		Header: map[string]string{"Retry-After": "5", "Cache-Control": "no-store"},
	}
}

// fromRule maps a rule's refusal to the 400 Python sends, with its closed reason.
func fromRule(r *rules.Refusal) *apix.Error {
	return refuse(400, causeReason(r.Cause), r.Detail)
}

func causeReason(c rules.Cause) apix.Reason {
	switch c {
	case rules.CauseRedirectMissing:
		return ReasonRedirectMissing
	case rules.CauseRedirectMalformed:
		return ReasonRedirectMalformed
	case rules.CauseRedirectNotLoopback:
		return ReasonRedirectNotLoopback
	case rules.CauseRedirectScheme:
		return ReasonRedirectScheme
	case rules.CauseChallengeMissing:
		return ReasonChallengeMissing
	case rules.CauseChallengeMalformed:
		return ReasonChallengeMalformed
	case rules.CauseChallengeMethod:
		return ReasonChallengeMethod
	case rules.CauseVerifierMissing:
		return ReasonVerifierMissing
	case rules.CauseVerifierMalformed:
		return ReasonVerifierMalformed
	case rules.CauseVerifierMismatch:
		return ReasonVerifierMismatch
	case rules.CauseRedirectMismatch:
		return ReasonRedirectMismatch
	}
	return apix.ReasonInvalidRequest
}

// denied is the answer to a provider error on the callback (routers/auth.py:449-458).
func denied(errorParam string) *apix.Error {
	reason := ReasonProviderErrorOther
	switch rules.ClassifyDenial(errorParam) {
	case rules.DenialCancelled:
		reason = ReasonConsentCancelled
	case rules.DenialProvider:
		reason = ReasonProviderError
	case rules.DenialOther:
	}
	return refuse(400, reason, "Auth error: "+errorParam)
}

// sessionRefusal maps a TakeSession error. Any other error is returned as it is.
func sessionRefusal(err error) error {
	switch {
	case errors.Is(err, ErrAbsent):
		return refuse(400, ReasonSessionUnknown, detailSessionUnknown)
	case errors.Is(err, ErrCorrupt):
		return refuse(400, ReasonSessionCorrupt, detailSessionUnknown)
	case errors.Is(err, ErrUnavailable):
		return storeDown()
	}
	return err
}

// grantRefusal maps a RedeemGrant error.
func grantRefusal(err error) error {
	switch {
	case errors.Is(err, ErrAbsent):
		return refuse(400, ReasonCodeUnknown, detailCodeUnknown)
	case errors.Is(err, ErrCorrupt):
		return refuse(400, ReasonCodeCorrupt, detailCodeUnknown)
	case errors.Is(err, ErrUnavailable):
		return storeDown()
	}
	return err
}

// consentUnconfigured is Python's 500 for a provider whose consent URL cannot be built
// (routers/auth.py:835-838, 863-866), or nil when it can.
func consentUnconfigured(p rules.Provider, c Consent) *apix.Error {
	clientID, missingID := c.GoogleClientID, "Google client ID not configured"
	if p == rules.ProviderApple {
		clientID, missingID = c.AppleClientID, "Apple client ID not configured"
	}
	switch {
	case clientID == "":
		return refuse(500, ReasonProviderNotConfigured, missingID)
	case c.BaseURL == "":
		return refuse(500, ReasonProviderNotConfigured, "BASE_API_URL not configured")
	}
	return nil
}

// exchangeDetails are the details Python sends for one provider's failed code exchange
// (Google: routers/auth.py:914, 944, 959 and an unhandled transport error; Apple: :996,
// 1043, 1058, 1085, 1229).
type exchangeDetails struct {
	unconfigured, refused, incomplete, unreachable string
}

func detailsFor(p rules.Provider) exchangeDetails {
	if p == rules.ProviderApple {
		return exchangeDetails{
			unconfigured: "Apple authentication not properly configured. Missing environment variables.",
			refused:      "Failed to exchange Apple authorization code",
			incomplete:   "No ID token received from Apple",
			unreachable:  "Failed to exchange Apple code for tokens",
		}
	}
	return exchangeDetails{
		unconfigured: "Google OAuth not properly configured",
		refused:      "Failed to exchange Google code",
		incomplete:   "Invalid Google token response",
		unreachable:  detailInternal,
	}
}

// exchangeRefusal maps a Providers.Exchange error.
func exchangeRefusal(p rules.Provider, err error) error {
	d := detailsFor(p)
	switch {
	case errors.Is(err, ErrNotConfigured):
		return refuse(500, ReasonProviderNotConfigured, d.unconfigured)
	case errors.Is(err, ErrSecret):
		return refuse(500, ReasonProviderNotConfigured, "Failed to generate Apple client secret")
	case errors.Is(err, ErrRefused):
		return refuse(400, ReasonProviderRefused, d.refused)
	case errors.Is(err, ErrIncomplete):
		return refuse(400, ReasonProviderIncomplete, d.incomplete)
	case errors.Is(err, ErrUnreachable):
		return refuse(500, ReasonProviderUnreachable, d.unreachable)
	}
	return err
}

// tokenFailure maps an Identity.SignIn or Minter.Mint error. Python answers every failure on
// this path with one 502 (routers/auth.py:779-799); the reason says which step failed.
func tokenFailure(err error, minting bool) error {
	reason := ReasonIdentityUnreachable
	switch {
	case minting && errors.Is(err, ErrNotConfigured):
		reason = ReasonMintUnavailable
	case minting:
		reason = ReasonMintFailed
	case errors.Is(err, ErrNotConfigured):
		reason = ReasonIdentityNotConfigured
	case errors.Is(err, ErrRefused):
		reason = ReasonIdentityRefused
	case errors.Is(err, ErrIncomplete):
		reason = ReasonIdentityIncomplete
	case errors.Is(err, ErrUnreachable):
	default:
		return err
	}
	return refuse(502, reason, detailTokenFailed)
}
