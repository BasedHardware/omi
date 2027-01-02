package rules

import (
	"math"
	"slices"
	"strconv"
	"strings"
)

// Response is a response the shell gives without the unit: status, the closed reason, the
// body and headers.
type Response struct {
	Status int
	Reason string
	// Detail is sent as {"detail": Detail}, FastAPI's envelope. HasDetail is false for a
	// response with no envelope.
	Detail    any
	HasDetail bool
	// Raw is the whole body of a response that is not an envelope (the clock-skew refusal).
	Raw    any
	Header map[string]string
}

// Body is the whole JSON body, or nil for a response with none.
func (r Response) Body() any {
	switch {
	case r.Raw != nil:
		return r.Raw
	case r.HasDetail:
		return map[string]any{"detail": r.Detail}
	}
	return nil
}

func detail(status int, reason string, value any) Response {
	return Response{Status: status, Reason: reason, Detail: value, HasDetail: true}
}

// Reasons the shell's fixed responses carry, as apix spells them.
const (
	ReasonUnauthenticated    = "unauthenticated"
	ReasonForbidden          = "forbidden"
	ReasonAccountDeleting    = "account_deleting"
	ReasonAccountErased      = "account_erased"
	ReasonGateUnavailable    = "gate_unavailable"
	ReasonRateLimited        = "rate_limited"
	ReasonLimiterUnavailable = "limiter_unavailable"
	ReasonBodyTooLarge       = "body_too_large"
	ReasonDeadline           = "deadline"
	ReasonClockSkew          = "clock_skew"
	ReasonNoRoute            = "no_route"
	ReasonMethodNotAllowed   = "method_not_allowed"
	ReasonCORSRefused        = "cors_refused"
)

// GateRefused is the 403 for a blocking marker (backend/utils/other/endpoints.py:126-134).
func GateRefused(d GateDecision) Response {
	return detail(403, ReasonAccountDeleting, map[string]any{"code": d.Code, "status": d.Status, "retryable": false})
}

// GateUnavailable is the 503 for a marker that could not be read (endpoints.py:103-118).
func GateUnavailable() Response {
	return detail(503, ReasonGateUnavailable, map[string]any{"code": "account_deletion_state_unavailable", "retryable": true})
}

// Erased is the 410 for a write that would recreate an erased account (backend/main.py:123-125).
func Erased() Response { return detail(410, ReasonAccountErased, "Account has been erased.") }

// RateLimited is the 429 for a spent window (endpoints.py:782-790).
func RateLimited(retryAfter, maximum int64) Response {
	seconds := strconv.FormatInt(retryAfter, 10)
	r := detail(429, ReasonRateLimited, "Rate limit exceeded. Try again in "+seconds+"s.")
	r.Header = map[string]string{
		"X-RateLimit-Limit": strconv.FormatInt(maximum, 10), "X-RateLimit-Remaining": "0", "Retry-After": seconds,
	}
	return r
}

// LimiterUnavailable is the 503 of a fail-closed route when the limiter is down (endpoints.py:772-776).
func LimiterUnavailable() Response {
	return detail(503, ReasonLimiterUnavailable, "Rate limiter unavailable")
}

// SubjectMissing is the refusal when a limited route's principal has nothing to key the
// counter by: 401 for a missing tenant (endpoints.py:805), 403 for a missing key identity (:802).
func SubjectMissing(subject string) Response {
	if subject == SubjectUID {
		return detail(401, ReasonUnauthenticated, "Authenticated subject missing")
	}
	return detail(403, ReasonForbidden, "Missing API key identity")
}

// BodyTooLarge is the 413 for a body over the route's bound.
func BodyTooLarge() Response { return detail(413, ReasonBodyTooLarge, "Request body too large") }

// DeadlineExceeded is the 504 with no body (backend/utils/other/timeout.py:158).
func DeadlineExceeded() Response { return Response{Status: 504, Reason: ReasonDeadline} }

// NoRoute is Starlette's 404.
func NoRoute() Response { return detail(404, ReasonNoRoute, "Not Found") }

// MethodNotAllowed is Starlette's 405 with the methods the path does accept.
func MethodNotAllowed(allowed []string) Response {
	r := detail(405, ReasonMethodNotAllowed, "Method Not Allowed")
	sorted := slices.Clone(allowed)
	slices.Sort(sorted)
	r.Header = map[string]string{"Allow": strings.Join(sorted, ", ")}
	return r
}

// Internal is the 500 for a panic or an unclassified error. The body never says which.
func Internal(reason string) Response { return detail(500, reason, "Internal Server Error") }

// MissingAuthorization and InvalidAuthorization are the user mechanisms' two refusals
// (endpoints.py:346-349,358-360).
func MissingAuthorization() Response {
	return detail(401, ReasonUnauthenticated, "Authorization header not found")
}

// InvalidAuthorization is the 401 for a malformed or refused bearer token.
func InvalidAuthorization() Response {
	return detail(401, ReasonUnauthenticated, "Invalid authorization token")
}

// AdminRefused is the admin key's 403. Routes that read X-Admin-Key say one thing
// (backend/routers/fair_use_admin.py:117-118), routes that read secret-key another
// (backend/routers/announcements.py:213-215).
func AdminRefused(sentXAdminKey bool) Response {
	if sentXAdminKey {
		return detail(403, ReasonForbidden, "Invalid admin key")
	}
	return detail(403, ReasonForbidden, "You are not authorized to perform this action")
}

// OIDCProblem is why an internal identity token was refused. The set is closed.
type OIDCProblem uint8

// The OIDC refusals, in the order backend/utils/cloud_tasks.py:745-776 checks them.
const (
	OIDCNotConfigured OIDCProblem = iota + 1
	OIDCMissingBearer
	OIDCInvalidToken
	OIDCUnexpectedIdentity
)

// OIDCRefused is the 403 for an internal identity token.
func OIDCRefused(problem OIDCProblem) Response {
	text := ""
	switch problem {
	case OIDCNotConfigured:
		text = "Task dispatch not configured on this service"
	case OIDCMissingBearer:
		text = "Missing bearer token"
	case OIDCInvalidToken:
		text = "Invalid OIDC token"
	case OIDCUnexpectedIdentity:
		text = "Unexpected token identity"
	}
	return detail(403, ReasonForbidden, text)
}

// OIDCIdentity decides whether a verified token's claims are the configured invoker's
// (cloud_tasks.py:770-771).
func OIDCIdentity(email string, emailVerified bool, invoker string) bool {
	return invoker != "" && email == invoker && emailVerified
}

// ClockSkew decides the stale-request refusal (backend/utils/other/timeout.py:105-123).
// header is the x-request-start-time value, now the server's Unix time; maxAge and
// allowance are in seconds. A missing, unparsable or non-finite header never refuses.
func ClockSkew(header string, now, maxAge, allowance float64) (Response, bool) {
	client, ok := pythonFloat(header)
	if !ok {
		return Response{}, false
	}
	age := now - client
	if age <= maxAge+allowance {
		return Response{}, false
	}
	// Python's round(age, 1): correctly rounded from the exact binary value, ties to even.
	skew, err := strconv.ParseFloat(strconv.FormatFloat(age, 'f', 1, 64), 64)
	if err != nil {
		return Response{}, false
	}
	return Response{Status: 408, Reason: ReasonClockSkew, Raw: map[string]any{
		"error":        "clock_skew",
		"message":      "Request rejected — your device clock may be out of sync",
		"server_time":  now,
		"client_time":  client,
		"skew_seconds": skew,
		"hint":         "Check your device date/time settings and enable automatic time",
	}}, true
}

// pythonFloat parses a header the way Python's float() does for the values a client can
// send: surrounding space is ignored and a single underscore may sit between two digits.
// A value that does not parse, and NaN or an infinity, is reported as absent.
func pythonFloat(text string) (float64, bool) {
	text = strings.TrimSpace(text)
	if text == "" {
		return 0, false
	}
	if strings.Contains(text, "_") {
		for i := range len(text) {
			if text[i] == '_' && (i == 0 || i == len(text)-1 || !digit(text[i-1]) || !digit(text[i+1])) {
				return 0, false
			}
		}
		text = strings.ReplaceAll(text, "_", "")
	}
	if strings.ContainsAny(text, "xXpP") {
		return 0, false
	}
	value, err := strconv.ParseFloat(text, 64)
	if err != nil || math.IsNaN(value) || math.IsInf(value, 0) {
		return 0, false
	}
	return value, true
}

func digit(b byte) bool { return b >= '0' && b <= '9' }

// StatusClass is the bounded status label: "2xx" to "5xx", or "other".
func StatusClass(status int) string {
	if status < 100 || status > 599 {
		return "other"
	}
	return strconv.Itoa(status/100) + "xx"
}

// BearerProblem is why an Authorization header yields no token. The set is closed.
type BearerProblem uint8

// The bearer problems.
const (
	BearerOK BearerProblem = iota
	// BearerMissing is an absent or empty header.
	BearerMissing
	// BearerMalformed is a header that is not exactly two space-separated parts.
	BearerMalformed
)

// Bearer extracts the token the way the user mechanisms do (endpoints.py:346-351): the
// header split on single spaces must have exactly two parts, and the second is the token.
// The scheme word is not checked, as in Python.
func Bearer(header string) (string, BearerProblem) {
	if header == "" {
		return "", BearerMissing
	}
	parts := strings.Split(header, " ")
	if len(parts) != 2 {
		return "", BearerMalformed
	}
	return parts[1], BearerOK
}

// FirebaseKeyMismatch mirrors wrong_key_family_detail for app endpoints.
// Only the public family name is included in the refusal.
func FirebaseKeyMismatch(header string) (Response, bool) {
	token, _ := Bearer(header)
	var usage string
	switch {
	case strings.HasPrefix(token, "omi_dev_"):
		usage = "Developer API keys (omi_dev_...) only authenticate the Developer API under /v1/dev/ " +
			"(for example GET /v1/dev/user/memories)"
	case strings.HasPrefix(token, "omi_mcp_"):
		usage = "MCP API keys (omi_mcp_...) only authenticate the MCP endpoints under /v1/mcp/ " +
			"(for example GET /v1/mcp/memories, GET /v1/mcp/conversations) and the MCP server at /v1/mcp/sse"
	default:
		return Response{}, false
	}
	return detail(401, ReasonUnauthenticated, usage+". This endpoint requires a Firebase ID token from a signed-in Omi app."), true
}

// ClientAddress picks the client address the way the limiter keys it. With no trusted
// proxy it is the connection's remote host. With n trusted proxy hops it is the entry n
// from the right of X-Forwarded-For; when the header is shorter than that, or the entry is
// longer than any address (it becomes part of a counter's key), the remote host.
func ClientAddress(remoteAddr string, forwardedFor []string, trustedHops int) string {
	if trustedHops > 0 {
		var entries []string
		for _, header := range forwardedFor {
			for part := range strings.SplitSeq(header, ",") {
				if trimmed := strings.TrimSpace(part); trimmed != "" {
					entries = append(entries, trimmed)
				}
			}
		}
		if len(entries) >= trustedHops {
			if entry := entries[len(entries)-trustedHops]; len(entry) <= maxAddressLength {
				return entry
			}
		}
	}
	return hostOf(remoteAddr)
}

// maxAddressLength is longer than any textual IP address with a zone (an IPv6 address is
// at most 45 characters).
const maxAddressLength = 64

func hostOf(addr string) string {
	if strings.HasPrefix(addr, "[") {
		if end := strings.Index(addr, "]"); end > 0 {
			return addr[1:end]
		}
		return addr
	}
	if host, _, found := strings.Cut(addr, ":"); found && strings.Count(addr, ":") == 1 {
		return host
	}
	return addr
}

// ReasonShutdown is the reason of a request cut off by the end of the shutdown grace.
const ReasonShutdown = "shutdown"

// ShuttingDown is the retryable 503 for a request still running when the shutdown grace
// ended. The words are Python's for a retryable overload (backend/utils/other/endpoints.py:78-88).
func ShuttingDown() Response {
	r := detail(503, ReasonShutdown, "Service temporarily unavailable. Try again shortly.")
	r.Header = map[string]string{"Retry-After": "1"}
	return r
}

// BodyUnreadable is FastAPI's 400 for a request body that could not be read.
func BodyUnreadable() Response {
	return detail(400, "invalid_request", "There was an error parsing the body")
}
