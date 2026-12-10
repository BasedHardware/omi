package apix

import (
	"context"
	"crypto/sha256"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// routeIdentity names the route a call serves, for Operation.
type routeIdentity struct {
	unit, method, pattern string
}

// call is the one implementation of Call. It holds the request's context so that Err can
// report cancellation; it lives only as long as the handler it is passed to.
type call struct {
	done      func() error
	stopped   func() error
	principal Principal
	route     routeIdentity
	idemKey   string
	requestID string
}

// newCall mints the capability for one request. stopped, when not nil, reports the server's
// shutdown deadline, so a handler that outlives the grace commits nothing.
func newCall(ctx context.Context, stopped func() error, principal Principal, route routeIdentity, idemKey, requestID string) Call {
	return &call{
		done: ctx.Err, stopped: stopped, principal: principal, route: route,
		idemKey: idemKey, requestID: requestID,
	}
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

func (c *call) Tenant() string       { return c.principal.Tenant }
func (c *call) Principal() Principal { return c.principal }

func (c *call) Operation(name string) string {
	material := rules.OperationMaterial(rules.OperationFacts{
		Tenant: c.principal.Tenant, Unit: c.route.unit, Method: c.route.method, Pattern: c.route.pattern,
		IdempotencyKey: c.idemKey, RequestID: c.requestID, Step: name,
	})
	sum := sha256.Sum256([]byte(material))
	return hex.EncodeToString(sum[:])[:rules.OperationIDLength]
}

func (c *call) sealed() {}
