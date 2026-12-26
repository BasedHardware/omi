package payments

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Defaults selects Stripe only when no payout method is set.
type Defaults interface {
	DefaultStripe(context.Context, apix.Call) error
}

// Connect accepts signed onboarding updates independently of checkout events.
func Connect(store Defaults, verify apix.SignedVerifier) apix.Unit {
	return apix.Unit{Name: "payment-connect", Reasons: []apix.Reason{"connect_refused"}, Routes: []apix.Route{{
		Method: "POST", Pattern: "/v1/stripe/connect/webhook",
		Policy: apix.Policy{
			Auth: []apix.AuthClass{apix.AuthSignedToken}, Effect: apix.EffectMutation,
			Deletion: apix.GateEnforced, Surface: apix.SurfaceWebhook, DataDomain: apix.DomainBilling,
			MaxBodyBytes: 2 << 20, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(),
			Headers: []string{"Stripe-Signature"},
		},
		Verify: verify,
		Handle: func(ctx context.Context, c apix.Call, _ apix.Input) (apix.Output, error) {
			if c.Tenant() != "" {
				if err := store.DefaultStripe(ctx, c); err != nil {
					return apix.Output{}, err
				}
			}
			return apix.Output{Body: map[string]string{"status": "success"}}, nil
		},
	}}}
}
