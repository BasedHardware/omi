package apix

import (
	"context"
	"errors"
	"strconv"
)

// Reason is why a request ended as it did: the closed label on the request metric and the
// log line. It is never on the wire. A unit declares its own in reasons.go; the shell's
// are below.
type Reason string

// The shell's reasons. A unit may not declare one of these names.
const (
	// ReasonOK is a served request.
	ReasonOK Reason = "ok"
	// ReasonAdminImpersonation is a served request authenticated by AuthAdminKeyUID.
	ReasonAdminImpersonation Reason = "admin_impersonation"
	ReasonUnauthenticated    Reason = "unauthenticated"
	ReasonForbidden          Reason = "forbidden"
	// ReasonAuthUnavailable is an authenticator that could not decide.
	ReasonAuthUnavailable Reason = "auth_unavailable"
	ReasonAccountDeleting Reason = "account_deleting"
	ReasonAccountErased   Reason = "account_erased"
	// ReasonGateUnavailable is a deletion marker that could not be read: refused, never
	// allowed.
	ReasonGateUnavailable    Reason = "gate_unavailable"
	ReasonBYOKKeyMissing     Reason = "byok_key_missing"
	ReasonBYOKKeyMismatch    Reason = "byok_key_mismatch"
	ReasonRateLimited        Reason = "rate_limited"
	ReasonLimiterUnavailable Reason = "limiter_unavailable"
	ReasonBodyTooLarge       Reason = "body_too_large"
	ReasonBadJSON            Reason = "bad_json"
	ReasonInvalidRequest     Reason = "invalid_request"
	ReasonDeadline           Reason = "deadline"
	ReasonClockSkew          Reason = "clock_skew"
	// ReasonClientClosed is a request whose client went away before the response.
	ReasonClientClosed     Reason = "client_closed"
	ReasonNoRoute          Reason = "no_route"
	ReasonMethodNotAllowed Reason = "method_not_allowed"
	ReasonCORSRefused      Reason = "cors_refused"
	// ReasonShutdown is a request still running when the server's shutdown grace ended.
	ReasonShutdown Reason = "shutdown"
	// ReasonPanic is a handler that panicked.
	ReasonPanic Reason = "panic"
	// ReasonUnknown is an error nobody classified, or a reason nobody declared. Above zero
	// it is a bug.
	ReasonUnknown Reason = "unknown"
)

// ShellReasons returns every reason the shell itself can emit.
func ShellReasons() []Reason {
	return []Reason{
		ReasonOK, ReasonAdminImpersonation, ReasonUnauthenticated, ReasonForbidden, ReasonAuthUnavailable,
		ReasonAccountDeleting, ReasonAccountErased, ReasonGateUnavailable,
		ReasonBYOKKeyMissing, ReasonBYOKKeyMismatch, ReasonRateLimited,
		ReasonLimiterUnavailable, ReasonBodyTooLarge, ReasonBadJSON, ReasonInvalidRequest, ReasonDeadline,
		ReasonClockSkew, ReasonClientClosed, ReasonNoRoute, ReasonMethodNotAllowed, ReasonCORSRefused,
		ReasonShutdown, ReasonPanic, ReasonUnknown,
	}
}

// ErrForwardDetail requests one handoff after an admitted read found enrichment debt.
// Only the detail route with CanForwardDetail may return it.
var ErrForwardDetail = errors.New("apid: forward deferred detail")

// ForwardDetail is ErrForwardDetail that names why Python must answer, for the handoff's counter.
func ForwardDetail(reason string) error { return forwardDetailError{reason} }

type forwardDetailError struct{ reason string }

func (e forwardDetailError) Error() string      { return ErrForwardDetail.Error() + ": " + e.reason }
func (forwardDetailError) Is(target error) bool { return target == ErrForwardDetail }

type forwardReasonKey struct{}

func withForwardReason(ctx context.Context, err error) context.Context {
	if forward, ok := errors.AsType[forwardDetailError](err); ok {
		return context.WithValue(ctx, forwardReasonKey{}, forward.reason)
	}
	return ctx
}

// ForwardReason is the reason a detail handoff was requested, read by Config.DetailFallback.
func ForwardReason(ctx context.Context) string {
	if reason, ok := ctx.Value(forwardReasonKey{}).(string); ok {
		return reason
	}
	return ""
}

// ErrAccountErased is what an adapter returns when a write would recreate a permanently
// erased account. The shell answers 410 {"detail":"Account has been erased."}, as
// backend/main.py:123-125 does for ErasedAccountMutationRefused.
var ErrAccountErased = errors.New("apix: account has been erased")

// Error is a response a handler knows how to give. A handler returns one for every case it
// knows; any other error is a 500 with reason unknown.
type Error struct {
	// Status is the HTTP status Python returns for this case.
	Status int
	// Reason is declared by the unit, or one of the shell's.
	Reason Reason
	// Detail is marshalled as {"detail": Detail}: a string, or the structured value Python
	// sends.
	Detail any
	// Raw replaces the JSON detail envelope when non-nil. Set Content-Type in Header.
	Raw []byte
	// Header is added to the response (Retry-After and the like).
	Header map[string]string
}

// Error names the status and reason. It never includes Detail, which can quote the request.
func (e *Error) Error() string {
	return "apix: " + strconv.Itoa(e.Status) + " " + string(e.Reason)
}

// Issue is one entry of FastAPI's validation error list.
type Issue struct {
	// Type is pydantic's error type, for example "missing" or "int_parsing".
	Type string
	// Loc is where the value was: "body", "query", "path" or "header", then the field path.
	Loc []any
	// Msg is pydantic's message. The parity oracle normalises it away.
	Msg string
	// Input is the offending value as FastAPI echoes it; nil is sent as null.
	Input any
	// Context is optional Pydantic validation metadata.
	Context map[string]any
}

// Invalid is a 422 in FastAPI's list shape, for a decode function to return.
func Invalid(issues ...Issue) *Error {
	wire := make([]issueWire, 0, len(issues))
	for _, issue := range issues {
		loc := issue.Loc
		if loc == nil {
			loc = []any{}
		}
		wire = append(wire, issueWire{Type: issue.Type, Loc: loc, Msg: issue.Msg, Input: issue.Input, Context: issue.Context})
	}
	return &Error{Status: 422, Reason: ReasonInvalidRequest, Detail: wire}
}

// BadJSON is FastAPI's response to a body that is not JSON: 422, type json_invalid, located
// at the zero-based character position where decoding stopped.
func BadJSON(offset int64) *Error {
	return &Error{Status: 422, Reason: ReasonBadJSON, Detail: []issueWire{{
		Type: "json_invalid", Loc: []any{"body", offset}, Msg: "JSON decode error", Input: struct{}{},
	}}}
}

type issueWire struct {
	Type    string         `json:"type"`
	Loc     []any          `json:"loc"`
	Msg     string         `json:"msg"`
	Input   any            `json:"input"`
	Context map[string]any `json:"ctx,omitempty"`
}
