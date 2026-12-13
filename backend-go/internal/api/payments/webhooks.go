package payments

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// StripeVerifier authenticates the original payload and Stripe-Signature header.
type StripeVerifier interface {
	VerifyStripe(ctx context.Context, call apix.Call, body []byte, signature string) error
}

// PushVerifier authenticates a Pub/Sub push Authorization header.
type PushVerifier interface {
	VerifyPush(ctx context.Context, call apix.Call, authorization string) error
}
