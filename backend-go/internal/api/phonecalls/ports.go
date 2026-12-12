package phonecalls

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Numbers reads and changes the owner's verified phone numbers. Every method acts for
// call.Tenant() only and is refused for an owner being deleted.
type Numbers interface {
	// List returns the owner's numbers in document order. It returns ErrNumberMalformed,
	// ErrNumberUnreadable or ErrNumbersOverflow instead of a partial or unreadable list.
	List(ctx context.Context, call apix.Call) ([]Number, error)
	// Primary returns the owner's primary number, opened. found is false when the owner
	// has none. It returns ErrNumberUnreadable for a sealed number that does not open.
	Primary(ctx context.Context, call apix.Call) (number string, found bool, err error)
	// Get returns ErrNumberNotFound when the owner has no record with that id.
	Get(ctx context.Context, call apix.Call, id string) (Record, error)
	// Delete removes a record; an absent one is not an error.
	Delete(ctx context.Context, call apix.Call, id string) error
	// Save records a number Twilio reports verified and consumes the caller's claim, in one
	// transaction. It returns the record's id: the existing record's when the owner already
	// has the number. It returns ErrClaimLost, and writes nothing, when the claim is no
	// longer the caller's; and ErrRecordRefused joined to the store's error when the write
	// is refused.
	Save(ctx context.Context, call apix.Call, phone string, callerID CallerID, now time.Time) (string, error)
}

// Claims keeps the pending row of a number being verified: who asked Twilio to call it.
type Claims interface {
	// Begin decides a verify request on the rows it reads and, when the decision is
	// rules.Start, writes the request's intent before any call is placed.
	Begin(ctx context.Context, call apix.Call, phone, operation string, now time.Time) (Beginning, error)
	// Placed records that Twilio accepted the operation's call, with its answer sealed. It
	// changes nothing when the row is no longer this operation's.
	Placed(ctx context.Context, call apix.Call, phone, operation string, result Validation) error
	// Withdraw deletes the operation's intent after Twilio definitely refused the call. It
	// changes nothing when the row is no longer this operation's.
	Withdraw(ctx context.Context, call apix.Call, phone, operation string) error
	// Standing reports the owner's record of the number, or else what the pending row
	// means to the caller. It writes nothing.
	Standing(ctx context.Context, call apix.Call, phone string, now time.Time) (Standing, error)
	// Drop deletes the pending row if it is still expired.
	Drop(ctx context.Context, call apix.Call, phone string, now time.Time) error
}

// Provider is Twilio's REST API. A failure is ErrProviderAlreadyValidating,
// ErrProviderRefused or ErrProviderUnavailable.
type Provider interface {
	// StartValidation asks Twilio to call the number; the person who answers enters the
	// returned code. It is the unit's paid call. Twilio takes no identity for it, so the
	// caller records its intent with Claims.Begin first and never calls twice for one
	// operation.
	StartValidation(ctx context.Context, call apix.Call, phone string) (Validation, error)
	// CallerID looks the number up among the account's verified caller ids.
	CallerID(ctx context.Context, call apix.Call, phone string) (callerID CallerID, found bool, err error)
	// DeleteCallerID removes a verified caller id. One that is already gone is not an error.
	DeleteCallerID(ctx context.Context, call apix.Call, sid string) error
}

// Usage is the free plan's monthly call counter.
type Usage interface {
	// Count returns the calls reserved in the month of now.
	Count(ctx context.Context, call apix.Call, now time.Time) (int64, error)
	// Reserve spends one of the month's slots for the call and reports whether it holds
	// one. A call that already asked gets its first answer and spends nothing more.
	Reserve(ctx context.Context, call apix.Call, callSID string, limit int64, now time.Time) (bool, error)
	// Holds reports whether the call already holds a slot from an earlier request.
	Holds(ctx context.Context, call apix.Call, callSID string) (bool, error)
}

// Entitlements resolves the caller's valid plan. The rule belongs to the billing unit.
type Entitlements interface {
	// Plan returns the caller's phone-call profile and the catalog's limits for it.
	Plan(ctx context.Context, call apix.Call) (rules.Plan, error)
}

// Overrides reads the stored operator override of the catalog's phone-call limits.
type Overrides interface {
	// Config returns the phone_call_config/default document, nil when there is none.
	Config(ctx context.Context, call apix.Call) (map[string]any, error)
}

// Signer holds the Twilio credentials. Neither method leaves the process.
type Signer interface {
	// AccessToken mints a call token for the identity, valid from now for rules.TokenTTL.
	AccessToken(identity string, now time.Time) (string, error)
	// ValidSignature reports whether signature is Twilio's for a request to the TwiML
	// route carrying these form fields.
	ValidSignature(fields map[string]string, signature string) bool
}

// Ports is everything the unit needs from outside.
type Ports struct {
	Numbers      Numbers
	Claims       Claims
	Provider     Provider
	Usage        Usage
	Entitlements Entitlements
	Overrides    Overrides
	Signer       Signer
	Clock        clock.Clock
}
