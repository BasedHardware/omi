package rules

import (
	"strings"
	"time"
)

// The keyed protocol's fixed windows and bounds. They are stored-data contracts shared with
// the Python gateway: changing one changes what an existing claim means.
const (
	// ClaimTTL is how long a key stays claimed. A key is never dispatched twice inside it.
	ClaimTTL = 30 * 24 * time.Hour
	// ResultTTL is how long a committed result can be replayed.
	ResultTTL = 24 * time.Hour
	// PendingWindow is how long a pending claim is reported as "still running". After it the
	// holder is presumed lost and the claim is indeterminate: held, never re-dispatched.
	PendingWindow = 5 * time.Minute
	// MaxResultBytes is the largest response body that is stored for replay.
	MaxResultBytes = 256 * 1024
	// MaxKeyedRequestBytes is the largest keyed request body.
	MaxKeyedRequestBytes = 1024 * 1024
)

// ProtocolCode is the "code" of a keyed-protocol error body.
type ProtocolCode string

// The protocol codes. The values are wire text shared with Python and with the Go client.
const (
	KeyedOK                    ProtocolCode = ""
	KeyedDisabled              ProtocolCode = "idempotency_disabled"
	KeyedInvalidKey            ProtocolCode = "idempotency_invalid_key"
	KeyedOwnerRequired         ProtocolCode = "idempotency_owner_required"
	KeyedProactivity           ProtocolCode = "idempotency_proactivity_unsupported"
	KeyedEnvironment           ProtocolCode = "idempotency_environment_unavailable"
	KeyedTooLarge              ProtocolCode = "idempotency_request_too_large"
	KeyedInvalidBody           ProtocolCode = "idempotency_invalid_body"
	KeyedNonStreamingObject    ProtocolCode = "idempotency_nonstreaming_object_required"
	KeyedOperationsRoute       ProtocolCode = "idempotency_operations_route_required"
	KeyedOwnerUnavailable      ProtocolCode = "idempotency_owner_unavailable"
	KeyedNotFound              ProtocolCode = "idempotency_not_found"
	KeyedConflict              ProtocolCode = "idempotency_conflict"
	KeyedPending               ProtocolCode = "idempotency_pending"
	KeyedIndeterminate         ProtocolCode = "idempotency_indeterminate"
	KeyedExpired               ProtocolCode = "idempotency_expired"
	KeyedStoreBusy             ProtocolCode = "idempotency_store_busy"
	KeyedStoreUnavailable      ProtocolCode = "idempotency_store_unavailable"
	KeyedManagedNotesRequired  ProtocolCode = "idempotency_managed_notes_required"
	KeyedNoCompletion          ProtocolCode = "idempotency_no_completion"
	keyedRetryAfterSeconds                  = "2"
	keyedEnvironmentDev                     = "dev"
	keyedEnvironmentProd                    = "prod"
	keyedEnvironmentLocal                   = "local"
	keyedProactivityFeature                 = "proactivity_v2_"
	keyedProactivityHeaderName              = "x-omi-proactivity-"
	keyedStatePendingText                   = "pending"
	keyedStateCommittedText                 = "committed"
	keyedStateIndeterminateTxt              = "indeterminate"
)

// KeyedStatus is the HTTP status and Retry-After of a protocol error.
func KeyedStatus(code ProtocolCode) (status int, retryAfter string) {
	switch code {
	case KeyedOK:
		return 200, ""
	case KeyedInvalidKey, KeyedOwnerRequired, KeyedProactivity, KeyedInvalidBody, KeyedNonStreamingObject,
		KeyedOperationsRoute, KeyedManagedNotesRequired:
		return 400, ""
	case KeyedOwnerUnavailable:
		return 403, ""
	case KeyedNotFound:
		return 404, ""
	case KeyedConflict, KeyedIndeterminate, KeyedNoCompletion:
		return 409, ""
	case KeyedPending:
		return 409, keyedRetryAfterSeconds
	case KeyedExpired:
		return 410, ""
	case KeyedTooLarge:
		return 413, ""
	case KeyedStoreBusy:
		return 503, keyedRetryAfterSeconds
	case KeyedDisabled, KeyedEnvironment, KeyedStoreUnavailable:
		return 503, ""
	}
	return 503, ""
}

// KeyedErrorBody is {"error":{"code":C,"message":C}}: the code is the whole message, so no
// stored or remote text can leak through a protocol error.
func KeyedErrorBody(code ProtocolCode) Value {
	inner := Value{Kind: KindObject, Obj: []Member{
		{Key: "code", Val: String(string(code))},
		{Key: "message", Val: String(string(code))},
	}}
	return Value{Kind: KindObject, Obj: []Member{{Key: "error", Val: inner}}}
}

// KeyedEnvironmentKnown reports whether the configured environment name is one the protocol
// recognises. An unrecognised name refuses every keyed call: a claim's scope includes the
// environment, so guessing one would split or merge operations.
func KeyedEnvironmentKnown(environment string) bool {
	switch environment {
	case keyedEnvironmentDev, keyedEnvironmentProd, keyedEnvironmentLocal:
		return true
	}
	return false
}

// KeyedAdmission is what the keyed POST checks before it touches the store.
type KeyedAdmission struct {
	Enabled bool
	// Keys are the values of every Idempotency-Key header on the request.
	Keys        []string
	Environment string
	Caller      Caller
	// HeaderNames are the lower-cased names of the request's headers.
	HeaderNames []string
}

// AdmitKeyed decides whether a keyed POST may claim, in the order Python reports refusals.
func AdmitKeyed(in KeyedAdmission) (string, ProtocolCode) {
	if len(in.Keys) != 1 {
		return "", KeyedInvalidKey
	}
	if !in.Enabled {
		return "", KeyedDisabled
	}
	if !CanonicalUUID(in.Keys[0]) {
		return "", KeyedInvalidKey
	}
	if strings.HasPrefix(in.Caller.UsageFeature, keyedProactivityFeature) {
		return "", KeyedProactivity
	}
	for _, name := range in.HeaderNames {
		if strings.HasPrefix(name, keyedProactivityHeaderName) {
			return "", KeyedProactivity
		}
	}
	if !KeyedEnvironmentKnown(in.Environment) {
		return "", KeyedEnvironment
	}
	if !OwnerID(in.Caller.UserUID, false) {
		return "", KeyedOwnerRequired
	}
	return in.Keys[0], KeyedOK
}

// AdmitLookup decides whether a keyed GET may read.
func AdmitLookup(enabled bool, key, environment string, caller Caller) ProtocolCode {
	if !enabled {
		return KeyedDisabled
	}
	if !CanonicalUUID(key) {
		return KeyedInvalidKey
	}
	if !KeyedEnvironmentKnown(environment) {
		return KeyedEnvironment
	}
	if !OwnerID(caller.UserUID, false) {
		return KeyedOwnerRequired
	}
	return KeyedOK
}

// KeyedBody parses a keyed request body. Only a JSON object that does not ask to stream can
// be keyed: a stream cannot be stored and replayed as one result.
func KeyedBody(raw []byte) (Value, ProtocolCode) {
	if len(raw) > MaxKeyedRequestBytes {
		return Value{}, KeyedTooLarge
	}
	body, err := ParseJSON(raw)
	if err != nil {
		return Value{}, KeyedInvalidBody
	}
	if body.Kind != KindObject {
		return Value{}, KeyedNonStreamingObject
	}
	if stream, has := body.Get("stream"); has && (stream.Kind != KindBool || stream.Bool) {
		return Value{}, KeyedNonStreamingObject
	}
	return body, KeyedOK
}

// ClaimState is the stored state of a keyed operation.
type ClaimState uint8

// The claim states. ClaimUnknown is any stored text this version does not recognise; it is
// treated as indeterminate, never as free to dispatch.
const (
	ClaimUnknown ClaimState = iota
	ClaimPending
	ClaimCommitted
	ClaimIndeterminate
)

// States lists every claim state.
func States() []ClaimState {
	return []ClaimState{ClaimUnknown, ClaimPending, ClaimCommitted, ClaimIndeterminate}
}

// ParseClaimState reads the stored state text.
func ParseClaimState(text string) ClaimState {
	switch text {
	case keyedStatePendingText:
		return ClaimPending
	case keyedStateCommittedText:
		return ClaimCommitted
	case keyedStateIndeterminateTxt:
		return ClaimIndeterminate
	}
	return ClaimUnknown
}

// Text is the stored form of a state.
func (s ClaimState) Text() string {
	switch s {
	case ClaimPending:
		return keyedStatePendingText
	case ClaimCommitted:
		return keyedStateCommittedText
	case ClaimIndeterminate, ClaimUnknown:
		return keyedStateIndeterminateTxt
	}
	return keyedStateIndeterminateTxt
}

// Claim is the stored claim as a decision reads it.
type Claim struct {
	State           ClaimState
	Environment     string
	StartedAt       time.Time
	ExpiresAt       time.Time
	ResultExpiresAt time.Time
	Token           string
}

// ReadDecision is what an existing claim means for a request that presents its key.
type ReadDecision uint8

// The read decisions.
const (
	// ReadReplay means the committed result may be returned.
	ReadReplay ReadDecision = iota + 1
	ReadConflict
	ReadPending
	ReadIndeterminate
	ReadExpired
	ReadWrongEnvironment
)

// ReadClaim decides what an existing claim answers. fingerprintMatches is true for a lookup,
// which presents no body.
//
// The order matters and is Python's: a claim from another environment is a store fault
// before anything else; an expired claim is expired even for a different body; a different
// body is a conflict even while the first is running.
func ReadClaim(claim Claim, environment string, fingerprintMatches bool, now time.Time) ReadDecision {
	switch {
	case claim.Environment != environment:
		return ReadWrongEnvironment
	case !now.Before(claim.ExpiresAt):
		return ReadExpired
	case !fingerprintMatches:
		return ReadConflict
	case claim.State == ClaimPending && now.Before(claim.StartedAt.Add(PendingWindow)):
		return ReadPending
	case claim.State != ClaimCommitted:
		return ReadIndeterminate
	case !now.Before(claim.ResultExpiresAt):
		return ReadExpired
	}
	return ReadReplay
}

// ReadCode is the protocol error for a read decision; ReadReplay has none.
func ReadCode(decision ReadDecision) ProtocolCode {
	switch decision {
	case ReadReplay:
		return KeyedOK
	case ReadConflict:
		return KeyedConflict
	case ReadPending:
		return KeyedPending
	case ReadIndeterminate:
		return KeyedIndeterminate
	case ReadExpired:
		return KeyedExpired
	case ReadWrongEnvironment:
		return KeyedStoreUnavailable
	}
	return KeyedStoreUnavailable
}

// SettleDecision is what the holder of a claim may write after its provider call.
type SettleDecision uint8

// The settle decisions.
const (
	// SettleCommit stores the result and marks the claim committed.
	SettleCommit SettleDecision = iota + 1
	// SettleIndeterminate marks the claim indeterminate: the call's outcome is unknown or
	// cannot be stored, and the key must never be dispatched again.
	SettleIndeterminate
	// SettleLost means this holder no longer owns the claim and must write nothing.
	SettleLost
	SettleExpired
	SettleWrongEnvironment
)

// Settle decides the holder's write. found is false when the claim document is gone.
//
// Only the holder of the claim token may settle: a claim someone else already moved, or one
// that vanished, is reported indeterminate to the client and left untouched.
func Settle(claim Claim, found bool, token, environment string, hasResult bool, resultBytes int, now time.Time) SettleDecision {
	switch {
	case !found || claim.State != ClaimPending || claim.Token != token:
		return SettleLost
	case claim.Environment != environment:
		return SettleWrongEnvironment
	case !now.Before(claim.ExpiresAt):
		return SettleExpired
	case !hasResult || resultBytes > MaxResultBytes:
		return SettleIndeterminate
	}
	return SettleCommit
}

// ResultExpiry is when a result committed now stops being replayable: a day, or the claim's
// own expiry if that is sooner.
func ResultExpiry(now, claimExpires time.Time) time.Time {
	if expiry := now.Add(ResultTTL); expiry.Before(claimExpires) {
		return expiry
	}
	return claimExpires
}

// Storable reports whether a response may be committed as a key's result. A server error is
// not a result: what the provider did is unknown, so the claim becomes indeterminate.
func Storable(status int) bool { return status > 0 && status < 500 }

// PackResult is the plaintext that is sealed: two bytes of status, then the body.
func PackResult(status int, body []byte) []byte {
	out := make([]byte, 0, len(body)+2)
	out = append(out, byte(status>>8&0xff), byte(status&0xff))
	return append(out, body...)
}

// UnpackResult reverses PackResult.
func UnpackResult(plain []byte) (int, []byte, bool) {
	if len(plain) < 2 {
		return 0, nil, false
	}
	return int(plain[0])<<8 | int(plain[1]), plain[2:], true
}

// LookupCode is the protocol error for a lookup that found a committed result with the
// given status. Only a completion (200) can be looked up; a stored refusal has none.
func LookupCode(status int) ProtocolCode {
	if status == 200 {
		return KeyedOK
	}
	return KeyedNotFound
}

// CanonicalUUID reports whether s is a UUID in its one canonical text form: 36 characters,
// lower-case hexadecimal, hyphens at 8, 13, 18 and 23.
func CanonicalUUID(s string) bool {
	if len(s) != 36 {
		return false
	}
	for i := range len(s) {
		c := s[i]
		if i == 8 || i == 13 || i == 18 || i == 23 {
			if c != '-' {
				return false
			}
			continue
		}
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') {
			return false
		}
	}
	return true
}

// RequestID accepts a caller's X-Omi-Request-Id only as a UUID, in either letter case, and
// returns its canonical form. Anything else is replaced by a fresh id so that a client can
// not write free text into logs and the ledger.
func RequestID(header string, present bool) (string, bool) {
	if !present {
		return "", false
	}
	candidate := PyStrip(header)
	if len(candidate) > 64 {
		candidate = candidate[:64]
	}
	lowered := strings.ToLower(candidate)
	return lowered, CanonicalUUID(lowered)
}
