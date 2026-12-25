// Package rules holds the sign-in unit's decisions as pure functions.
//
// Nothing here reads a clock, Redis or a network. The handlers gather the request values,
// call a rule, and act on what it decided. A value that must be checked before use
// (a redirect URI, a PKCE challenge, a provider, a lifetime) is a type with unexported fields
// and one constructor, so code that holds one holds a checked one.
package rules

// Cause is why a rule refused a value. The set is closed.
type Cause uint8

// The causes.
const (
	// CauseRedirectMissing: no redirect URI was given.
	CauseRedirectMissing Cause = iota + 1
	// CauseRedirectMalformed: the redirect URI has no scheme or holds a character outside
	// printable ASCII.
	CauseRedirectMalformed
	// CauseRedirectNotLoopback: an http redirect URI that is not exactly a loopback origin.
	CauseRedirectNotLoopback
	// CauseRedirectScheme: a scheme that is not allowed to receive a code.
	CauseRedirectScheme
	// CauseChallengeMissing: no PKCE challenge.
	CauseChallengeMissing
	// CauseChallengeMalformed: a PKCE challenge outside the RFC 7636 alphabet or length.
	CauseChallengeMalformed
	// CauseChallengeMethod: a PKCE method other than S256.
	CauseChallengeMethod
	// CauseVerifierMissing: no PKCE verifier.
	CauseVerifierMissing
	// CauseVerifierMalformed: a PKCE verifier outside the RFC 7636 alphabet or length.
	CauseVerifierMalformed
	// CauseVerifierMismatch: the verifier does not hash to the challenge.
	CauseVerifierMismatch
	// CauseRedirectMismatch: the token request's redirect URI is not the one the code was
	// issued for.
	CauseRedirectMismatch
)

// Refusal is a refused value: the cause, and the detail string Python sends for it.
type Refusal struct {
	Cause  Cause
	Detail string
}

// TTL is the lifetime of a stored sign-in record, in whole seconds, always positive.
type TTL struct{ seconds int }

// The lifetimes Python uses for both records (routers/auth.py:410, 484).
const (
	SessionSeconds = 300
	GrantSeconds   = 300
)

// NewTTL returns a lifetime. Zero and negative lifetimes do not exist, so a record cannot be
// written without an expiry.
func NewTTL(seconds int) (TTL, bool) {
	if seconds <= 0 {
		return TTL{}, false
	}
	return TTL{seconds: seconds}, true
}

// Seconds returns the lifetime. The zero TTL returns 0, which the store refuses.
func (t TTL) Seconds() int { return t.seconds }

// Provider is a sign-in provider. The set is closed.
type Provider uint8

// The providers.
const (
	ProviderGoogle Provider = iota + 1
	ProviderApple
)

// Providers lists every provider.
func Providers() []Provider { return []Provider{ProviderGoogle, ProviderApple} }

// ParseProvider reads the wire name. Matching is exact, as in Python.
func ParseProvider(name string) (Provider, bool) {
	switch name {
	case "google":
		return ProviderGoogle, true
	case "apple":
		return ProviderApple, true
	}
	return 0, false
}

// String is the wire name.
func (p Provider) String() string {
	switch p {
	case ProviderGoogle:
		return "google"
	case ProviderApple:
		return "apple"
	}
	return ""
}

// ID is the Firebase provider id.
func (p Provider) ID() string {
	switch p {
	case ProviderGoogle:
		return "google.com"
	case ProviderApple:
		return "apple.com"
	}
	return ""
}

// CallbackPath is the path the provider sends the browser back to.
func (p Provider) CallbackPath() string {
	switch p {
	case ProviderGoogle:
		return "/v1/auth/callback/google"
	case ProviderApple:
		return "/v1/auth/callback/apple"
	}
	return ""
}
