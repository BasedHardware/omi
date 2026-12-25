package rules

import (
	"slices"
	"strings"
)

// exposedHeaders is the list at backend/main.py:148-160, joined as Starlette sends it.
const exposedHeaders = "X-Omi-Effective-Limit, X-Omi-Has-More, X-Omi-Next-Offset, X-Omi-Next-Cursor, " +
	"X-Next-Cursor, X-Scan-Truncated, X-Omi-Memory-Canonical-Lifecycle-Exposed, " +
	"X-Omi-Memory-Default-Delete-Supported, X-Omi-Memory-Device-Scope-Supported, " +
	"X-Omi-Memory-Next-Cursor, X-Omi-List-Truncated"

// preflightMethod is the method of a CORS preflight request.
const preflightMethod = "OPTIONS"

// corsMethods is what Starlette answers for allow_methods=["*"].
const corsMethods = "DELETE, GET, HEAD, OPTIONS, PATCH, POST, PUT"

// CORSFacts is the part of a request the CORS decision reads.
type CORSFacts struct {
	// Options is true for the preflight method.
	Options bool
	// Origin is the Origin header; empty for a request that is not cross-origin.
	Origin string
	// RequestMethod and RequestHeaders are the two Access-Control-Request-* headers.
	RequestMethod, RequestHeaders string
	// Allowed is the configured list of exact origins.
	Allowed []string
}

// CORSDecision is what the shell does for a request's CORS headers.
type CORSDecision struct {
	// Preflight is true when the request is a preflight: the shell answers it and no route
	// runs. Status and Body are then the whole response.
	Preflight bool
	Status    int
	Body      string
	// Header is added to the response: of the preflight, or of the route's own response.
	Header map[string]string
}

// CORS reproduces Starlette's CORSMiddleware as backend/main.py:142-163 configures it:
// explicit origins, no credentials, every method and header allowed, eleven headers exposed.
// A request with no Origin is untouched. An origin that is not on the list gets the exposed
// header list but no Access-Control-Allow-Origin, so a browser withholds the response, and
// its preflight is refused with 400.
func CORS(f CORSFacts) CORSDecision {
	if f.Origin == "" {
		return CORSDecision{}
	}
	allowed := slices.Contains(f.Allowed, f.Origin)
	if f.Options && f.RequestMethod != "" {
		header := map[string]string{
			"Access-Control-Allow-Methods": corsMethods,
			"Access-Control-Max-Age":       "600",
			"Vary":                         "Origin",
		}
		if f.RequestHeaders != "" {
			header["Access-Control-Allow-Headers"] = f.RequestHeaders
		}
		if !allowed {
			return CORSDecision{Preflight: true, Status: 400, Body: "Disallowed CORS origin", Header: header}
		}
		header["Access-Control-Allow-Origin"] = f.Origin
		return CORSDecision{Preflight: true, Status: 200, Body: "OK", Header: header}
	}
	if !allowed {
		return CORSDecision{Header: map[string]string{"Access-Control-Expose-Headers": exposedHeaders}}
	}
	return CORSDecision{Header: map[string]string{
		"Access-Control-Allow-Origin": f.Origin, "Access-Control-Expose-Headers": exposedHeaders, "Vary": "Origin",
	}}
}

// ValidOrigins reports whether a configured origin list is acceptable: no wildcard and no
// empty entry (backend/main.py:140-141 refuses "*" at start-up).
func ValidOrigins(origins []string) bool {
	return !slices.ContainsFunc(origins, func(o string) bool { return o == "*" || strings.TrimSpace(o) != o || o == "" })
}
