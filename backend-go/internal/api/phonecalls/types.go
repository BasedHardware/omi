// Package phonecalls is the phone-calls API unit: verify a phone number as a Twilio caller
// id, poll the verification, list and remove verified numbers, mint a call token, and
// answer Twilio's TwiML callback. It does no I/O: the handlers order rule and port calls.
// Design, crash and race table, departures: docs/ports/phone-calls/DESIGN.md.
package phonecalls

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
)

// Number is one verified phone number as the list route serves it.
type Number struct {
	ID          string
	PhoneNumber string
	// FriendlyName is nil when the record stores none.
	FriendlyName *string
	// VerifiedAt is the stored ISO-8601 time, served as stored.
	VerifiedAt string
	IsPrimary  bool
}

// Record is what removing a number needs to know of it.
type Record struct {
	ID string
	// ProviderSID is the caller id's sid at Twilio, empty when the record has none.
	ProviderSID string
}

// Validation is Twilio's answer to a validation request, as the verify route serves it.
type Validation struct {
	// VerificationSID is the sid of the call Twilio places to the number.
	VerificationSID string
	PhoneNumber     string
	// ValidationCode is the code the person enters on that call.
	ValidationCode string
}

// StatusPending is the status of every started verification.
const StatusPending = "pending"

// CallerID is a verified caller id at Twilio.
type CallerID struct {
	SID          string
	FriendlyName *string
}

// Beginning is what Claims.Begin found and did.
type Beginning struct {
	// Already is true when the owner has a record of the number; nothing was written.
	Already bool
	// Decision is the rule's decision otherwise. On rules.Start the intent row was written.
	Decision rules.Decision
	// Result is the recorded answer of the same operation, on rules.Replay.
	Result Validation
}

// Standing is what Claims.Standing found.
type Standing struct {
	// RecordID is the id of the owner's record of the number, empty when there is none.
	RecordID string
	// Claim is the pending row's standing when there is no record.
	Claim rules.Standing
}

// Checked is the answer of a verification poll.
type Checked struct {
	Verified bool
	// ID is the record's id when Verified.
	ID string
}

// Token is a call token as served.
type Token struct {
	AccessToken string
	TTLSeconds  int64
	Identity    string
}

// What a port returns, besides an error of its own platform.
var (
	// ErrNumberNotFound means the owner has no record with that id.
	ErrNumberNotFound = errors.New("phonecalls: phone number not found")
	// ErrNumberMalformed means a stored record lacks a field the wire model requires.
	ErrNumberMalformed = errors.New("phonecalls: stored phone number is malformed")
	// ErrNumberUnreadable means a sealed number did not open.
	ErrNumberUnreadable = errors.New("phonecalls: stored phone number does not open")
	// ErrNumbersOverflow means the owner has more records than one page reads.
	ErrNumbersOverflow = errors.New("phonecalls: more phone numbers than one page reads")
	// ErrClaimLost means the pending row stopped being the caller's before the record
	// could be written.
	ErrClaimLost = errors.New("phonecalls: the claim on the number is no longer the caller's")
	// ErrRecordRefused marks a record write the store refused after Twilio reported the
	// number verified. It is joined to the store's own error.
	ErrRecordRefused = errors.New("phonecalls: the verified number's record was refused")
	// ErrProviderAlreadyValidating is Twilio error 21450: the number is verified already,
	// or a validation of it is in progress.
	ErrProviderAlreadyValidating = errors.New("phonecalls: provider reports the number verified or being validated")
	// ErrProviderRefused means Twilio definitely did not act: a 4xx answer.
	ErrProviderRefused = errors.New("phonecalls: provider refused the request")
	// ErrProviderUnavailable means the outcome at Twilio is unknown: no answer, a 5xx, or
	// an answer that could not be read. Twilio may have acted.
	ErrProviderUnavailable = errors.New("phonecalls: provider outcome unknown")
	// ErrPlansUnported means the caller's plan cannot be resolved because the billing
	// unit's adapter does not exist yet.
	ErrPlansUnported = errors.New("phonecalls: plan resolution is not ported")
)
