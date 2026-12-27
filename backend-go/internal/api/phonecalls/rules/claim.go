package rules

import "time"

// ClaimTTL is how long a claim on a number being verified stands.
const ClaimTTL = 300 * time.Second

// Claim is the pending row of a number being verified, as stored.
type Claim struct {
	Exists bool
	// UID names the user whose validation call Twilio accepted. Python writes only this.
	UID string
	// Claimant names the user whose request is about to place, or may have placed, a call
	// that is not yet recorded as accepted.
	Claimant string
	// Operation is the paid call's identity, empty on a row Python wrote.
	Operation string
	// Created is when the claim was made; Dated is false when the stored value is missing
	// or cannot be read as a time.
	Created time.Time
	Dated   bool
	// HasResult is true when the row carries the accepted call's sealed answer.
	HasResult bool
}

// Expired reports whether the claim no longer stands: older than the TTL, or undated.
func (c Claim) Expired(now time.Time) bool {
	return !c.Dated || now.Sub(c.Created) > ClaimTTL
}

func (c Claim) holder() string {
	if c.UID != "" {
		return c.UID
	}
	return c.Claimant
}

// Decision is what a verify request does about the claim it found. The set is closed.
type Decision uint8

// The decisions.
const (
	// Start writes this request's intent and places the validation call.
	Start Decision = iota + 1
	// Replay answers with the recorded result of the same operation; no call is placed.
	Replay
	// Held refuses: another user holds the claim, or this same operation already reached
	// Twilio's door and its outcome is not recorded. No call is placed.
	Held
)

// Begin decides a verify request. A missing or expired claim is replaced. Another user's
// live claim holds the number. The same user asking again is a new request, unless it
// carries the operation of the stored claim: then it is a retry, answered from the record
// or held, never paid twice.
func Begin(claim Claim, uid, operation string, now time.Time) Decision {
	switch {
	case !claim.Exists || claim.Expired(now):
		return Start
	case claim.holder() != uid:
		return Held
	case operation == "" || claim.Operation != operation:
		return Start
	case claim.UID == uid && claim.HasResult:
		return Replay
	}
	return Held
}

// Standing is what a pending row means to the user polling it. The set is closed.
type Standing uint8

// The standings.
const (
	// Mine means Twilio accepted this user's validation call and the claim still stands.
	Mine Standing = iota + 1
	// NotMine means no claim, another user's, or one whose call is not recorded as accepted.
	NotMine
	// Expired means the row is past its TTL or undated: it is deleted, whoever reads it.
	Expired
)

// Stand decides a poll. Expiry is judged before ownership, as Python does.
func Stand(claim Claim, uid string, now time.Time) Standing {
	switch {
	case !claim.Exists:
		return NotMine
	case claim.Expired(now):
		return Expired
	case claim.UID != "" && claim.UID == uid:
		return Mine
	}
	return NotMine
}

// Owns reports whether a claim row is still the one this operation wrote, so that only its
// own writer records a result on it or withdraws it.
func Owns(claim Claim, uid, operation string) bool {
	return claim.Exists && claim.holder() == uid && claim.Operation == operation
}
