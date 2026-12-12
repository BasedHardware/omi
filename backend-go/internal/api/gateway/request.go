package gateway

import (
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The request headers this unit reads.
const (
	headerAuthorization  = "authorization"
	headerCaller         = "x-omi-service-caller"
	headerUserUID        = "x-omi-user-uid"
	headerTenantID       = "x-omi-tenant-id"
	headerFeature        = "x-omi-llm-feature"
	headerAppPlatform    = "x-omi-app-platform"
	headerLane           = "x-omi-lane"
	headerClientPlatform = "x-omi-client-platform"
	headerRequestID      = "x-omi-request-id"
	headerIdempotencyKey = "idempotency-key"
	headerAck            = "X-Omi-Idempotency-Key"
)

// proactivityHeaders are the budget envelope headers; a keyed request may carry none.
func proactivityHeaders() []string {
	return []string{"x-omi-proactivity-item", "x-omi-proactivity-producer", "x-omi-proactivity-call", "x-omi-proactivity-step"}
}

// readHeaders is the Policy.Headers list of every service route. The bearer token and the
// forwarded provider keys are credentials and are not listed: the shell has to hand them
// over another way (docs/ports/gateway/requests/apix-gateway-shell.md).
func readHeaders() []string {
	return append([]string{
		headerCaller, headerUserUID, headerTenantID, headerFeature, headerAppPlatform, headerLane,
		headerClientPlatform, headerRequestID, headerIdempotencyKey, budgetHeader, summaryBudgetHeader,
	}, proactivityHeaders()...)
}

func header(in apix.Input, name string) rules.Header {
	if in.Header == nil {
		return rules.Header{}
	}
	value := in.Header(name)
	if in.HeaderValues != nil {
		value = strings.Join(in.HeaderValues(name), ", ")
	}
	return rules.Header{Value: value, Present: value != ""}
}

// The shell strips Authorization before invoking a handler. Bind the caller
// metadata to the principal minted by verify for this request.
func (u *unit) admit(call apix.Call, in apix.Input) (rules.Caller, rules.Denial) {
	principal := call.Principal()
	caller, denial := u.caller(in, principal.Class == apix.AuthSignedToken)
	if denial == rules.Admitted && (caller.UserUID != principal.Tenant || caller.Name != principal.RateKey) {
		return rules.Caller{}, rules.DenyInvalidCaller
	}
	return caller, denial
}

func (u *unit) caller(in apix.Input, matches bool) (rules.Caller, rules.Denial) {
	return rules.Admit(rules.Admission{
		TokenConfigured: u.cfg.ServiceToken != "", TokenMatches: matches, Allowed: u.cfg.AllowedCallers,
		Caller: header(in, headerCaller), UserUID: header(in, headerUserUID), TenantID: header(in, headerTenantID),
		UsageFeature: header(in, headerFeature), AppPlatform: header(in, headerAppPlatform),
		ProductLane: header(in, headerLane), ClientPlatform: header(in, headerClientPlatform),
		Lanes: u.cfg.Lanes, Platforms: u.cfg.ClientPlatforms,
	})
}

// verify is the routes' authentication: a service token, a caller name on the allow-list
// and the end user the service says it acts for. The tenant is that asserted user.
func (u *unit) verify(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
	authorization := header(in, headerAuthorization)
	token, ok := rules.Bearer(authorization.Value, authorization.Present)
	matches := ok && subtle.ConstantTimeCompare([]byte(token), []byte(u.cfg.ServiceToken)) == 1
	caller, denial := u.caller(in, matches)
	if refused := denied(denial); refused != nil {
		if refused.Header == nil {
			refused.Header = make(map[string]string)
		}
		refused.Header[headerRequestID] = u.requestID(in)
		return apix.Principal{}, refused
	}
	if u.cfg.RejectForwardedKeys && u.hasForwardedKey(in) {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "forwarded provider keys are unavailable"}
	}
	return apix.Principal{Class: apix.AuthSignedToken, Tenant: caller.UserUID, RateKey: caller.Name}, nil
}

// denied is the response of a failed service authentication, or nil when it passed.
func denied(denial rules.Denial) *apix.Error {
	switch denial {
	case rules.Admitted:
		return nil
	case rules.DenyNotConfigured:
		return &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "llm gateway service auth is not configured"}
	case rules.DenyInvalidToken:
		return &apix.Error{
			Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "invalid service authentication",
			Header: map[string]string{"WWW-Authenticate": "Bearer"},
		}
	case rules.DenyMissingCaller:
		return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "missing service caller"}
	case rules.DenyInvalidCaller:
		return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "invalid service caller"}
	case rules.DenyCallerNotAllowed:
		return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "service caller is not allowed"}
	}
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "invalid service caller"}
}

func (u *unit) hasForwardedKey(in apix.Input) bool {
	if in.HeaderNames == nil {
		return u.credentials(in).Mode == BYOK
	}
	for _, name := range in.HeaderNames() {
		name = strings.ToLower(name)
		if strings.HasPrefix(name, "x-omi-byok-") && strings.HasSuffix(name, "-key") {
			return true
		}
	}
	return false
}

// credentials reads the forwarded provider keys of the configured providers.
func (u *unit) credentials(in apix.Input) Credentials {
	keys := map[string]string{}
	for _, provider := range u.cfg.BYOKProviders {
		if key := rules.PyStrip(header(in, "x-omi-byok-"+provider+"-key").Value); key != "" {
			keys[provider] = key
		}
	}
	return ForwardedCredentials(keys)
}

// requestID is the caller's request id when it is a canonical UUID, else a new one.
func (u *unit) requestID(in apix.Input) string {
	given := header(in, headerRequestID)
	if id, ok := rules.RequestID(given.Value, given.Present); ok {
		return id
	}
	return u.ports.Entropy.UUID()
}

// objectBody parses an ordinary request body, which must be a JSON object.
func objectBody(raw []byte) (rules.Value, *rules.Failure) {
	body, err := rules.ParseJSON(raw)
	if err != nil {
		failure := rules.InvalidRequest("request body must be valid JSON", "")
		return rules.Value{}, &failure
	}
	if body.Kind != rules.KindObject {
		failure := rules.InvalidRequest("request body must be an object", "")
		return rules.Value{}, &failure
	}
	return body, nil
}

// operationFor names the documents of one keyed operation: the SHA-256 of its scope.
func operationFor(caller rules.Caller, environment, key string) Operation {
	sum := sha256.Sum256(rules.ScopeDocument(rules.ScopeInput{
		Environment: environment, Caller: caller.Name, Owner: caller.UserUID, Tenant: caller.TenantID,
		HasTenant: caller.HasTenant, Key: key,
	}))
	return Operation{Owner: caller.UserUID, ID: hex.EncodeToString(sum[:]), Environment: environment}
}

// invocation is the part of the ledger record every attempt of this request shares.
func (u *unit) invocation(id, requestID string, caller rules.Caller, surface string, cred Credentials, lane string) rules.Invocation {
	feature := caller.UsageFeature
	if feature == "" {
		feature = lane
	}
	return rules.Invocation{
		ID: id, RequestID: requestID, Caller: caller, Feature: rules.PyStrip(feature), APISurface: surface,
		Payer: cred.Payer(), OccurredAt: u.ports.Clock.Now(),
	}
}
