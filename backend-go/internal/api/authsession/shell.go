package authsession

import "context"

// CLEANUP-NOTE: this file stands in for internal/platform/apix, which lane gp-01-apix had not
// published when this unit was written. Every type here has the name and shape the swarm
// contracts (§2 to §5) give its apix counterpart. When apix is on go-port/integration:
// delete this file, import apix, and replace Call, Reason, Error, Input, Output,
// HandlerFunc, Route, Policy, Unit and typed with apix.Call, apix.Reason, apix.Error,
// apix.Input, apix.Output, apix.HandlerFunc, apix.Route, apix.Policy, apix.Unit and
// apix.Typed. Nothing else in the unit or its adapters names these types except through
// this package. docs/ports/authsession/requests/apix-raw-body.md asks apix for the two
// Output fields the contracts do not have (Raw, Reason).

// Call is the capability of one request. The shell mints it; a port that can leave the
// process takes one, and nothing stores it.
type Call interface {
	// Err is non-nil once the request is cancelled or past its deadline.
	Err() error
	// Tenant is the authenticated owner. These routes take no credential, so it is "".
	Tenant() string
	// Operation is the stable id of an external call made by this request.
	Operation(name string) string
}

// Reason is the closed cause recorded for a response. It is never on the wire.
type Reason string

// Error is a refusal the unit knows: the status and detail Python sends, and why.
type Error struct {
	Status int
	Reason Reason
	// Detail is marshalled as {"detail": Detail}.
	Detail any
	Header map[string]string
}

// Error names the refusal by its reason. It carries no request value.
func (e *Error) Error() string { return "authsession: " + string(e.Reason) }

// Input is a read-only view of the request.
type Input struct {
	Path   func(name string) string
	Query  func(name string) []string
	Header func(name string) string
	Body   []byte
}

// Output is a response.
type Output struct {
	// Status is 200 when zero.
	Status int
	// Body is marshalled as JSON; nil with a nil Raw means no body.
	Body   any
	Header map[string]string
	// Raw is a body sent as it is (the two HTML pages), with the Content-Type in Header.
	Raw []byte
	// Reason is recorded for a response that is not an *Error.
	Reason Reason
}

// HandlerFunc serves one route.
type HandlerFunc func(ctx context.Context, call Call, in Input) (Output, error)

// Policy is one route's policy: the Go form of a route_policy_manifest.yaml entry.
type Policy struct {
	Auth         []string
	RateLimit    string
	Timeout      string
	MaxBodyBytes int64
	Surface      string
	DataDomain   string
	Deletion     string
	// Headers are the request headers the handler may read.
	Headers []string
}

// Route is one HTTP route.
type Route struct {
	Method  string
	Pattern string
	Policy  Policy
	Handle  HandlerFunc
}

// Unit is everything this unit contributes to the server.
type Unit struct {
	Name    string
	Routes  []Route
	Reasons []Reason
}

// typed adapts a decode function, a typed handler and an encode function, as apix.Typed
// does: decode is the boundary, and inside fn there is no re-validation.
func typed[Req, Resp any](
	decode func(Input) (Req, *Error),
	fn func(ctx context.Context, call Call, req Req) (Resp, error),
	encode func(Resp) Output,
) HandlerFunc {
	return func(ctx context.Context, call Call, in Input) (Output, error) {
		req, refusal := decode(in)
		if refusal != nil {
			return Output{}, refusal
		}
		resp, err := fn(ctx, call, req)
		if err != nil {
			return Output{}, err
		}
		return encode(resp), nil
	}
}
