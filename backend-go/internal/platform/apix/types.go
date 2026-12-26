// Package apix is the one HTTP shell every ported API unit mounts on.
//
// A unit contributes a Unit value: routes, each with a full Policy, and the reasons it can
// emit. Server.Mount validates all of it and builds one handler per route that runs a fixed
// order: request id, panic recovery, body bound, deadline, authentication, the
// account-deletion gate, request fences, the rate limit, the unit's handler, error mapping,
// one metric observation and one log line. A unit never sees net/http: Input, Output and Call are the
// boundary. The reasons, the Python lines each response reproduces and the crash and race
// table are in docs/ports/apix/DESIGN.md.
package apix

import (
	"context"
	"io"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/internal/callseal"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// Call is the capability of one authenticated request. Only this package mints one, after
// authentication and admission, and NewCallForTest mints one for tests. It must not be stored
// in a struct or captured by a goroutine: it is valid only until the handler returns.
//
// It satisfies docstore.Live, so a handler's adapter passes it to Store.Fenced and
// Store.FencedRead.
type Call interface {
	// Err is non-nil once the request is cancelled, past its deadline, or the server's
	// shutdown grace has ended. A port checks it before an effect.
	Err() error
	// Tenant is the authenticated owner uid; "" for AuthNone and service principals.
	Tenant() string
	// AudienceUID lazily verifies an optional Firebase credential for audience selection.
	// It returns "" when the route does not opt in or the credential cannot be verified.
	// Use Tenant for tenant authorization.
	AudienceUID() string
	// Principal is who the shell authenticated.
	Principal() Principal
	// Operation is a stable id for a paid or external call this request makes at the step
	// name. With an Idempotency-Key header it is the same on every retry of the request;
	// without one it is unique to this request.
	Operation(name string) string
	// Attribution names the request in an audit record. Use it for audit lines only.
	Attribution() Attribution
	sealed()
}

// Attribution is what an audit line may say about the request: the route pattern, never the
// URL path, whose ids are caller text; the socket peer's host (request.client.host, which
// uvicorn takes from the connection unless the peer is a trusted proxy) and the User-Agent.
type Attribution struct {
	Route, PeerHost, UserAgent string
}

// InputAttribution is Attribution for a fence on route, which sees every header.
func InputAttribution(in Input, route string) Attribution {
	a := Attribution{Route: route, PeerHost: auditRemoteHost(in.RemoteAddr)}
	if in.Header != nil {
		a.UserAgent = in.Header("User-Agent")
	}
	return a
}

// Principal is the authenticated caller.
type Principal struct {
	// Class is the mechanism that accepted the request.
	Class AuthClass
	// Tenant is the owner uid the request acts for; "" for a service principal.
	Tenant string
	// Scopes are API-key and MCP scopes; nil for a Firebase user.
	Scopes []string
	// RateKey is the limiter subject an API-key authenticator computed, in Python's form.
	// The shell uses it when the route's RateLimit.Subject is SubjectAPIKey or SubjectAppKey.
	RateKey string
	// Keys are the sorted provider names a request fence validated. Nil means none.
	Keys []string
}

// sameIdentity compares every Principal field except Keys, which belongs to request fences.
func (p Principal) sameIdentity(other Principal) bool {
	return p.Class == other.Class && p.Tenant == other.Tenant && p.RateKey == other.RateKey &&
		(p.Scopes == nil) == (other.Scopes == nil) && slices.Equal(p.Scopes, other.Scopes)
}

// Route is one HTTP route. Method and Pattern are the Python route's, byte for byte
// ("/v1/action-items/{action_item_id}"), so the route policy manifest keys match.
type Route struct {
	Method  string
	Pattern string
	// Policy is required in full; a zero or partial Policy does not mount.
	Policy Policy
	// Handle is produced by Typed.
	Handle HandlerFunc
	// Verify checks a signed request with the unit's own pure rule. It is required exactly
	// when Policy.Auth contains AuthSignedToken. It receives all headers and the bounded
	// request body.
	Verify SignedVerifier
	// Refused, when set on an upload route, gives a 503 its final headers and body. It sees
	// every 503 the handler or the shell answers and a failed UploadProxy hop, never an
	// incumbent's own response. A nil body keeps the original one.
	Refused func(Refusal) (header map[string]string, body any)
}

// Refusal is one upload 503 before it is written.
type Refusal struct {
	// Body is the encoded original body, nil when it has none.
	Body []byte
	// Header is a copy of the headers the reply adds.
	Header map[string]string
	// Request returns a request header the route's Policy lists.
	Request func(name string) string
	// Files are the names the handler reported through Input.Uploaded.
	Files []string
	Named bool
	// Upload is the whole request body when no name was reported and no byte was consumed.
	// Nil means the names cannot be known.
	Upload io.Reader
}

// HandlerFunc is produced by Typed; a unit never writes one by hand.
type HandlerFunc func(ctx context.Context, call Call, in Input) (Output, error)

// Typed adapts a decode function and a typed handler. decode is the boundary: it turns path
// values, query and body into Req (a domain type with no JSON tags) or returns an *Error
// (422). encode turns Resp into the wire form. Inside fn there is no re-validation.
func Typed[Req, Resp any](
	decode func(Input) (Req, *Error),
	fn func(ctx context.Context, call Call, req Req) (Resp, error),
	encode func(Resp) Output,
) HandlerFunc {
	return func(ctx context.Context, call Call, in Input) (Output, error) {
		req, refused := decode(in)
		if refused != nil {
			return Output{}, refused
		}
		resp, err := fn(ctx, call, req)
		if err != nil {
			return Output{}, err
		}
		return encode(resp), nil
	}
}

// Input is the read-only view of a request. It carries no net/http type.
type Input struct {
	// CanForwardDetail is set only on a gated, effect-free detail GET whose query a handoff may carry.
	CanForwardDetail bool
	// Path returns a path value by its name in the pattern.
	Path func(name string) string
	// Query returns every value of a query parameter.
	Query func(name string) []string
	// QueryNames enumerates decoded parameter names, including empty values.
	QueryNames func() ([]string, error)
	// Header returns a request header. A handler sees only the headers its Policy.Headers
	// lists. Authenticators and fences see all of them.
	Header func(name string) string
	// HeaderNames lists request headers for authenticators and fences only. Nil for handlers.
	HeaderNames func() []string
	// HeaderValues returns all values of an allowed request header, in receipt order.
	HeaderValues func(name string) []string
	// Body contains the original request bytes, bounded by Policy.MaxBodyBytes. It is nil
	// for an Authenticator, a fence or a BodyNone route.
	Body []byte
	// Upload is borrowed for the call only. Length is -1 for chunked transfers.
	Upload io.Reader
	Length int64
	// Uploaded reports every file name of a parsed upload, for Route.Refused. Nil outside
	// the shell.
	Uploaded func(names []string)
	// Method, URLPath, RemoteAddr and ClientIP describe the request for authenticators and
	// fences only, so an authenticator can attribute what it accepts. URLPath never carries
	// the query string. RemoteAddr is the socket peer; ClientIP is the address the rate
	// limiter keys by, which trusts X-Forwarded-For only up to the configured proxy hops.
	// All four are empty for handlers.
	Method     string
	URLPath    string
	RemoteAddr string
	ClientIP   string
}

// Output is a handler's response.
type Output struct {
	// ForwardUpload is valid only before the first custody effect.
	ForwardUpload bool
	// Status is the HTTP status; zero means 200.
	Status int
	// Body is marshalled with encoding/json; nil means no body.
	Body any
	// Raw is a complete response body written verbatim with Content-Length.
	// Set Content-Type in Header. A non-nil Raw takes precedence over Body and streams.
	Raw []byte
	// Reason labels a served response with a reason declared by the unit.
	// Empty and ReasonOK use the shell default. Admin impersonation keeps its shell reason.
	Reason Reason
	// Header is added to the response.
	Header map[string]string
	// Stream writes a streamed response (SSE or chunked) after the headers; nil for a
	// plain response. Body is ignored when a stream is set.
	Stream func(ctx context.Context, w StreamWriter) error
	// StreamWithCall is Stream for a stream that leaves the process (a fenced read or
	// write, a paid call). The shell passes it a Call that is valid for the stream's
	// lifetime: the handler's own Call ends when the handler returns, and a returned
	// function may not capture it. Set one of the two; when both are set, this one runs.
	StreamWithCall func(ctx context.Context, call Call, w StreamWriter) error
}

// StreamWriter is what a streamed response writes to.
type StreamWriter interface {
	Write(p []byte) (int, error)
	// Flush sends what was written to the client now.
	Flush() error
}

// Unit is everything one unit contributes. It is a value: building it does no I/O.
type Unit struct {
	// Name equals the directory name under internal/api, for example "action-items".
	Name   string
	Routes []Route
	// Reasons names every reason the unit can emit, each once. An emitted reason that is
	// not listed is counted as unknown.
	Reasons []Reason
}

// Series is the upper bound of request-counter series the unit adds: each route can carry
// each of the unit's reasons and each of the shell's. Mount charges it against
// Config.MaxSeries.
func (u Unit) Series() int {
	return rules.Series(len(u.Routes), len(u.Reasons), len(ShellReasons()))
}

// NewCallForTest is the internal bridge for apixtest.NewCall.
func NewCallForTest(ctx context.Context, token callseal.Token, spec callseal.Spec[Principal]) Call {
	if !token.Valid() {
		return nil
	}
	c := newCall(ctx, nil, spec.Principal, routeIdentity{
		unit: spec.Unit, method: spec.Method, pattern: spec.Pattern,
	}, spec.IdempotencyKey, "test-request")
	c.audienceUID = func() string { return spec.AudienceUID }
	return c
}
