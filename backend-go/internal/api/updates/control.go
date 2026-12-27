package updates

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type operatorStore interface {
	PromoteStable(context.Context, apix.Call, rules.StableChange, time.Time) (object, error)
	Admission(context.Context, apix.Call, bool, time.Time) (int64, error)
}
type operatorCache interface {
	Incident(context.Context, apix.Call, object, rules.Manifest, time.Time) (any, error)
	InvalidateStable(context.Context, apix.Call)
}
type emergencySource interface {
	Emergency(context.Context, apix.Call, string, time.Time) (rules.Manifest, bool)
}
type control struct {
	source    emergencySource
	publisher operatorCache
	store     operatorStore
	clock     clock.Clock
}

const (
	incidentPath  = "/v2/desktop/beta/breakglass"
	stablePath    = "/v2/desktop/channels/promote"
	admissionPath = "/v2/desktop/beta/admission"
)

// WithOperators adds the three Secret-Key operations to the publisher unit.
func WithOperators(unit apix.Unit, store operatorStore, cache operatorCache, source emergencySource, c clock.Clock) apix.Unit {
	u := control{source, cache, store, c}
	policy := publisherPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthAdminKey}
	unit.Routes = append(unit.Routes, []apix.Route{
		{Method: "POST", Pattern: incidentPath, Policy: policy, ValidateSecretKeyRequest: operator(incidentPath), Handle: apix.Typed(controlBody(incidentPath), u.breakglass, encodeObject)},
		{Method: "POST", Pattern: stablePath, Policy: policy, ValidateSecretKeyRequest: operator(stablePath), Handle: apix.Typed(controlBody(stablePath), u.promote, encodeObject)},
		{Method: "PUT", Pattern: admissionPath, Policy: policy, ValidateSecretKeyRequest: operator(admissionPath), Handle: apix.Typed(controlBody(admissionPath), u.admission, encodeObject)},
	}...)
	return unit
}
func (u control) now() time.Time { return u.clock.Now().UTC().Truncate(time.Microsecond) }

func (u control) admission(ctx context.Context, c apix.Call, r controlRequest) (object, error) {
	n, err := u.store.Admission(ctx, c, r.enabled, u.now())
	if err != nil {
		return nil, registryError(err)
	}
	return object{"promotion_enabled": r.enabled, "generation": n}, nil
}

// Retries can return an existing pointer. Preserve absence and explicit nulls.
func pointerFields(stored object, keys ...string) object {
	result := make(object, len(keys))
	for _, key := range keys {
		if value, exists := stored[key]; exists {
			result[key] = value
		}
	}
	return result
}
