package apix

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"sync"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// routeIdentity names the route a call serves, for Operation.
type routeIdentity struct {
	unit, method, pattern string
}

// call is the one implementation of Call. It holds the request's context so that Err can
// report cancellation; it lives only as long as the handler it is passed to.
type call struct {
	done        func() error
	stopped     func() error
	principal   Principal
	route       routeIdentity
	idemKey     string
	requestID   string
	audienceUID func() string
	attribution Attribution
	// admissionFenced: the gate admitted this tenant on an admission-only route (admission_fence.go).
	admissionFenced bool
}

// newCall mints the capability for one request. stopped, when not nil, reports the server's
// shutdown deadline, so a handler that outlives the grace commits nothing.
func newCall(ctx context.Context, stopped func() error, principal Principal, route routeIdentity, idemKey, requestID string) *call {
	return &call{
		done: ctx.Err, stopped: stopped, principal: principal, route: route,
		idemKey: idemKey, requestID: requestID,
	}
}

func (x *exchange) requestCall(ctx context.Context) *call {
	c := newCall(ctx, x.s.stoppedErr, x.principal, x.m.identity, x.r.Header.Get("Idempotency-Key"), x.requestID)
	c.admissionFenced = x.gated && admissionOnly(x.m.identity.method, x.m.identity.pattern)
	c.attribution = x.attribution()
	auth := x.s.auth[AuthFirebaseUser]
	if x.m.route.Policy.OptionalFirebaseAudience && auth != nil && x.r.Header.Get("Authorization") != "" {
		c.audienceUID = sync.OnceValue(func() string {
			principal, refused := auth.Authenticate(ctx, AuthFirebaseUser, x.authInput())
			if refused != nil {
				return ""
			}
			return principal.Tenant
		})
	}
	return c
}

func (c *call) AudienceUID() string {
	if c.audienceUID == nil || c.Err() != nil {
		return ""
	}
	return c.audienceUID()
}

func (c *call) Err() error {
	if err := c.done(); err != nil {
		return err
	}
	if c.stopped != nil {
		return c.stopped()
	}
	return nil
}

func (c *call) Tenant() string           { return c.principal.Tenant }
func (c *call) Attribution() Attribution { return c.attribution }

func (x *exchange) attribution() Attribution {
	return Attribution{Route: x.m.identity.pattern, PeerHost: auditRemoteHost(x.r.RemoteAddr), UserAgent: x.r.Header.Get("User-Agent")}
}
func (c *call) Principal() Principal { return c.principal }

func (c *call) Operation(name string) string {
	material := rules.OperationMaterial(rules.OperationFacts{
		Tenant: c.principal.Tenant, Unit: c.route.unit, Method: c.route.method, Pattern: c.route.pattern,
		IdempotencyKey: c.idemKey, RequestID: c.requestID, Step: name,
	})
	sum := sha256.Sum256([]byte(material))
	return hex.EncodeToString(sum[:])[:rules.OperationIDLength]
}

// AccountingCall binds a synchronous ledger write for an already incurred cost
// to its own bounded context. Preserve identity and the server shutdown fence.
func AccountingCall(ctx context.Context, original Call) Call {
	c, ok := original.(*call)
	if !ok {
		return original
	}
	ledger := *c
	ledger.done = ctx.Err
	return &ledger
}

func (c *call) sealed() {}
