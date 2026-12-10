package authsession

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// What an adapter reports. A handler matches these with errors.Is and maps each to a
// response; any other error is a fault the shell answers as 500 "unknown".
var (
	// ErrAbsent: no record under the id or code: expired, already taken, or never written.
	ErrAbsent = errors.New("authsession: no such record")
	// ErrCorrupt: a record exists but does not pass the checks its writer applies. It was
	// taken all the same.
	ErrCorrupt = errors.New("authsession: stored record is not valid")
	// ErrUnavailable: the store did not answer. A take may or may not have happened.
	ErrUnavailable = errors.New("authsession: store unavailable")

	// ErrNotConfigured: the deployment lacks the configuration for this call.
	ErrNotConfigured = errors.New("authsession: not configured")
	// ErrSecret: the provider client secret could not be made from the configured key.
	ErrSecret = errors.New("authsession: client secret could not be signed")
	// ErrRefused: the remote answered and said no.
	ErrRefused = errors.New("authsession: remote refused")
	// ErrIncomplete: the remote answered 200 without what a sign-in needs.
	ErrIncomplete = errors.New("authsession: remote answer is incomplete")
	// ErrUnreachable: no usable answer arrived. The remote may have acted.
	ErrUnreachable = errors.New("authsession: remote unreachable")
)

// Store keeps the two sign-in records. There is no read: a record is written once with a
// lifetime and taken once, atomically, so single use and expiry are the port's shape.
type Store interface {
	// StartSession writes the Pending record under id with its lifetime in the same command.
	StartSession(ctx context.Context, call apix.Call, id string, s Session, ttl rules.TTL) error
	// TakeSession returns the Pending record and removes it in one atomic step. Exactly one
	// of two concurrent callers gets it; the other gets ErrAbsent.
	TakeSession(ctx context.Context, call apix.Call, id string) (Session, error)
	// IssueGrant writes the Granted record under code with its lifetime in the same command.
	IssueGrant(ctx context.Context, call apix.Call, code string, g Grant, ttl rules.TTL) error
	// RedeemGrant returns the Granted record and removes it in one atomic step.
	RedeemGrant(ctx context.Context, call apix.Call, code string) (Grant, error)
}

// Providers exchanges a provider authorization code for that provider's tokens.
type Providers interface {
	Exchange(ctx context.Context, call apix.Call, p rules.Provider, code string) (Credentials, error)
}

// Identity is Firebase Authentication.
type Identity interface {
	// SignIn signs the provider credential in and reports the Firebase account. It returns
	// ErrIncomplete unless Firebase reports a completed sign-in.
	SignIn(ctx context.Context, call apix.Call, c Credentials) (Account, error)
	// SetDisplayName names an account that has no name.
	SetDisplayName(ctx context.Context, call apix.Call, uid, name string) error
}

// Minter signs a Firebase custom token for a uid.
type Minter interface {
	Mint(ctx context.Context, call apix.Call, uid string) (string, error)
}

// Referrals is the referral program's hook into sign-in. The default does nothing
// (docs/ports/authsession/requests/referral-claim-port.md).
type Referrals interface {
	// Accept checks a referral cookie and returns the code to carry through the flow.
	Accept(cookie string) (code string, ok bool)
	// Claim grants the referral to a newly created account. A failure does not fail sign-in.
	Claim(ctx context.Context, call apix.Call, uid, code string) error
}

// IDs makes the session ids and one-time codes: UUIDv4 text from a cryptographic source.
type IDs interface {
	New() (string, error)
}

// DevIdentity is the local Firebase Auth emulator. It is nil in every deployment that does
// not configure an emulator host, and the route then answers 404.
type DevIdentity interface {
	// EnsureUser creates the emulator user when it does not exist.
	EnsureUser(ctx context.Context, call apix.Call, uid, email string) error
	// Mint makes an emulator custom token, which only the emulator accepts.
	Mint(ctx context.Context, call apix.Call, uid string) (string, error)
}

// Consent is what a provider's consent URL is built from. An empty ClientID or BaseURL means
// that provider is not configured.
type Consent struct {
	BaseURL        string
	GoogleClientID string
	AppleClientID  string
}

// Ports is everything the unit needs from outside.
type Ports struct {
	Store     Store
	Providers Providers
	Identity  Identity
	Minter    Minter
	Referrals Referrals
	IDs       IDs
	// Dev is nil outside a local harness.
	Dev     DevIdentity
	Clock   clock.Clock
	Consent Consent
	Schemes rules.Schemes
}

// Validate reports a missing port. Dev may be nil.
func (p Ports) Validate() error {
	if p.Store == nil || p.Providers == nil || p.Identity == nil || p.Minter == nil ||
		p.Referrals == nil || p.IDs == nil || p.Clock == nil || len(p.Schemes.Names()) == 0 {
		return errors.New("authsession: a port, the clock or the redirect scheme allow-list is missing")
	}
	return nil
}

// NoReferrals is the Referrals port that accepts nothing and claims nothing.
type NoReferrals struct{}

// Accept accepts no cookie.
func (NoReferrals) Accept(string) (string, bool) { return "", false }

// Claim does nothing.
func (NoReferrals) Claim(context.Context, apix.Call, string, string) error { return nil }
