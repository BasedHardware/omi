// Package apix is a stand-in for internal/platform/apix, the swarm's one HTTP shell, which
// lane gp-01-apix had not published when this unit was written.
//
// CLEANUP-NOTE: delete this directory and change the telemetry unit's imports from
// internal/api/telemetry/apix to internal/platform/apix once the shell is on
// origin/go-port/integration. Every name here is the one in the swarm contracts (§2 to §5)
// as amended by docs/ports/apix/requests/contracts-delta.md on lane/gp-01-apix, so the swap
// is an import-path change plus whatever the compiler then reports. There is no server
// here: the unit is exercised by calling its typed handlers directly.
package apix

import (
	"context"
	"testing"
	"time"
)

// Call is the capability of one authenticated request. It satisfies docstore.Live.
type Call interface {
	Err() error
	Tenant() string
	Principal() Principal
	Operation(name string) string
	sealed()
}

// AuthClass is one authentication mechanism. The set is closed.
type AuthClass uint8

// The authentication classes.
const (
	AuthFirebaseUser AuthClass = iota + 1
	AuthDevAPIKey
	AuthMCPKey
	AuthMCPOAuth
	AuthAdminKey
	AuthAdminKeyUID
	AuthInternalOIDC
	AuthSupportCaller
	AuthSignedToken
	AuthNone
)

// Principal is who a request is.
type Principal struct {
	Class   AuthClass
	Tenant  string
	Scopes  []string
	RateKey string
}

// Reason is a closed, per-unit request outcome label. It is never on the wire.
type Reason string

// Reasons the shell reserves and a unit may return from a decode function.
const (
	ReasonInvalidRequest Reason = "invalid_request"
	ReasonBadJSON        Reason = "bad_json"
	ReasonBodyTooLarge   Reason = "body_too_large"
)

// Error is a known refusal: the HTTP status Python returns and its detail.
type Error struct {
	Status int
	Reason Reason
	Detail any
	Header map[string]string
}

func (e *Error) Error() string { return string(e.Reason) }

// Input is the read-only view of a request.
type Input struct {
	Path   func(name string) string
	Query  func(name string) []string
	Header func(name string) string
	Body   []byte
}

// StreamWriter writes a streamed response.
type StreamWriter interface {
	Write(p []byte) (int, error)
	Flush() error
}

// Output is a response. Status zero means 200; a nil Body means no body.
type Output struct {
	Status int
	Body   any
	Header map[string]string
	Stream func(ctx context.Context, w StreamWriter) error
	// Reason labels a success or a non-error outcome that should be countable. The
	// contracts have no field for it; see docs/ports/telemetry/requests/apix-shapes.md.
	Reason Reason
}

// HandlerFunc is produced by Typed.
type HandlerFunc func(ctx context.Context, call Call, in Input) (Output, error)

// Typed adapts a decode function, a typed handler and an encode function.
func Typed[Req, Resp any](
	decode func(Input) (Req, *Error),
	fn func(ctx context.Context, call Call, req Req) (Resp, error),
	encode func(Resp) Output,
) HandlerFunc {
	return func(ctx context.Context, call Call, in Input) (Output, error) {
		req, fail := decode(in)
		if fail != nil {
			return Output{}, fail
		}
		resp, err := fn(ctx, call, req)
		if err != nil {
			return Output{}, err
		}
		return encode(resp), nil
	}
}

// RateSubject says what a rate limit counts by.
type RateSubject uint8

// The rate subjects.
const (
	SubjectNone RateSubject = iota
	SubjectUID
)

// RateOutage says what a limited route does when the limiter cannot answer.
type RateOutage uint8

// The outage behaviours.
const (
	OutageNone RateOutage = iota
	OutageFailOpen
	OutageFailClosed
)

// RateLimit is one route's limit. NoRateLimit is the explicit "none".
type RateLimit struct {
	Name    string
	Subject RateSubject
	Max     int
	Window  time.Duration
	Outage  RateOutage
	none    bool
}

// NoRateLimit marks a route that is deliberately unlimited by the shell.
func NoRateLimit() RateLimit { return RateLimit{none: true} }

// TimeoutClass, Surface, DataDomain and DeletionGate mirror the route policy manifest.
type (
	TimeoutClass uint8
	Surface      uint8
	DataDomain   uint8
	DeletionGate uint8
)

// The manifest values this unit uses.
const (
	TimeoutDefaultMethod TimeoutClass = iota + 1

	SurfaceFirstPartyApp Surface = iota
	SurfaceAdmin
	SurfaceSharedPublic

	DomainMetrics DataDomain = iota
	DomainUserProfile
	DomainConversations
	DomainAnnouncements

	GateEnforced DeletionGate = iota
	GateNone
)

// BodyNone is the MaxBodyBytes of a route that takes no body.
const BodyNone int64 = -1

// Policy is one route's policy: the Go form of a route_policy_manifest.yaml entry.
type Policy struct {
	Auth         []AuthClass
	RateLimit    RateLimit
	Timeout      TimeoutClass
	MaxBodyBytes int64
	Surface      Surface
	DataDomain   DataDomain
	Deletion     DeletionGate
	Deprecated   bool
	Headers      []string
}

// Route is one HTTP route.
type Route struct {
	Method  string
	Pattern string
	Policy  Policy
	Handle  HandlerFunc
	// Verify is required exactly when Policy.Auth contains AuthSignedToken.
	Verify func(in Input, now time.Time) (Principal, *Error)
}

// Unit is everything one unit contributes.
type Unit struct {
	Name    string
	Routes  []Route
	Reasons []Reason
}

type testCall struct {
	principal Principal
	done      func() error
}

func (c testCall) Err() error                { return c.done() }
func (c testCall) Tenant() string            { return c.principal.Tenant }
func (c testCall) Principal() Principal      { return c.principal }
func (c testCall) Operation(n string) string { return "test-request:" + n }
func (testCall) sealed()                     {}

// CallForTest mints a Call for a test. It lives until the test ends.
func CallForTest(tb testing.TB, p Principal) Call {
	tb.Helper()
	ended := false
	tb.Cleanup(func() { ended = true })
	return testCall{principal: p, done: func() error {
		if ended {
			return context.Canceled
		}
		return nil
	}}
}
