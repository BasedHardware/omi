// Package authsession is the sign-in unit: the five /v1/auth routes of
// backend/routers/auth.py.
//
// A sign-in is three states. authorize stores a Session and sends the browser to the
// provider; the provider's callback takes the Session, exchanges the provider code and stores
// a Grant under a one-time code; the token route redeems the Grant against the PKCE verifier.
// A Session and a Grant can only be built from checked values, and the store hands each out
// once, so a handler never holds an unchecked or reusable record. The package does no I/O:
// Redis, the providers and the signer are ports.
package authsession

import (
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
)

// errIncomplete means a Session or Grant was assembled from a value that was not checked.
var errIncomplete = errors.New("authsession: a sign-in record needs a provider, a checked redirect URI and a checked challenge")

// Binding is what a sign-in is bound to from authorize to token: where the code may be
// delivered, who may redeem it, and what the flow is called in a duration reading.
type Binding struct {
	Provider  rules.Provider
	Redirect  rules.RedirectURI
	Challenge rules.Challenge
	// FlowID is the client's flow label, bounded by rules.FlowID.
	FlowID string
	// CreatedAt is when authorize ran. It is read for durations, never for a decision:
	// expiry belongs to Redis.
	CreatedAt time.Time
	// Referral is a referral code the Referrals port accepted, or "".
	Referral string
}

func (b Binding) check() error {
	if b.Provider.String() == "" || !b.Redirect.Valid() || !b.Challenge.Valid() {
		return errIncomplete
	}
	return nil
}

// Session is the Pending state: authorize ran, the provider has not called back.
type Session struct {
	binding Binding
	state   string
	stated  bool
}

// NewSession builds a Session. state is the client's own state value, echoed back with the
// code; stated is false when the client sent none.
func NewSession(b Binding, state string, stated bool) (Session, error) {
	if err := b.check(); err != nil {
		return Session{}, err
	}
	return Session{binding: b, state: state, stated: stated}, nil
}

// Binding returns what the session is bound to.
func (s Session) Binding() Binding { return s.binding }

// State returns the client's state value and whether it sent one.
func (s Session) State() (string, bool) { return s.state, s.stated }

// Credentials are the provider tokens a sign-in yields.
type Credentials struct {
	Provider    rules.Provider
	IDToken     string
	AccessToken string
	// FullName is the name Apple sends on a first authorization, or "".
	FullName string
}

// Grant is the Granted state: the provider tokens, bound to the session's redirect URI and
// challenge, waiting to be redeemed once.
type Grant struct {
	binding     Binding
	credentials Credentials
}

// Grant moves a session to Granted. The credentials must come from the session's provider.
func (s Session) Grant(c Credentials) (Grant, error) {
	return RestoreGrant(s.binding, c)
}

// RestoreGrant rebuilds a Grant from a stored record, applying the same checks.
func RestoreGrant(b Binding, c Credentials) (Grant, error) {
	if err := b.check(); err != nil {
		return Grant{}, err
	}
	if c.Provider != b.Provider || c.IDToken == "" {
		return Grant{}, errIncomplete
	}
	return Grant{binding: b, credentials: c}, nil
}

// Binding returns what the grant is bound to.
func (g Grant) Binding() Binding { return g.binding }

// Sealed returns the credentials for the store to write. Handlers use Redeem.
func (g Grant) Sealed() Credentials { return g.credentials }

// Redeem releases the credentials to a token request that names the grant's redirect URI and
// proves it holds the PKCE verifier (routers/auth.py:689-709). Both comparisons run in
// constant time.
func (g Grant) Redeem(redirectURI, verifier string) (Credentials, *rules.Refusal) {
	if subtle.ConstantTimeCompare([]byte(redirectURI), []byte(g.binding.Redirect.String())) != 1 {
		return Credentials{}, rules.RedirectMismatch()
	}
	if refusal := rules.CheckVerifier(verifier); refusal != nil {
		return Credentials{}, refusal
	}
	if !verifierMatches(verifier, g.binding.Challenge) {
		return Credentials{}, rules.VerifierMismatch()
	}
	return g.credentials, nil
}

// verifierMatches reports whether base64url(sha256(verifier)) is the challenge, comparing in
// constant time (RFC 7636 §4.6; Python's hmac.compare_digest at routers/auth.py:193).
func verifierMatches(verifier string, challenge rules.Challenge) bool {
	sum := sha256.Sum256([]byte(verifier))
	computed := base64.RawURLEncoding.EncodeToString(sum[:])
	return subtle.ConstantTimeCompare([]byte(computed), []byte(challenge.String())) == 1
}

// Account is what Firebase reports after signing a provider credential in.
type Account struct {
	UID string
	// NewUser is true when this sign-in created the Firebase user.
	NewUser bool
	// Named is true when the Firebase user already has a display name.
	Named bool
}
