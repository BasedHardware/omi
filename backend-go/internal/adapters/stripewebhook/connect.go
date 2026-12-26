package stripewebhook

import (
	"encoding/json"
	"errors"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Connect authenticates the original bytes before selecting an owner for the update.
func Connect(secret string) apix.SignedVerifier {
	return func(in apix.Input, now time.Time) (apix.Principal, *apix.Error) {
		const refused apix.Reason = "connect_refused"
		v, err := New(secret, clock.Fixed{T: now}, 0)
		if err != nil {
			return apix.Principal{}, &apix.Error{Status: 503, Reason: refused, Detail: "Webhook unavailable"}
		}
		invalid := &apix.Error{Status: 400, Reason: refused, Detail: "Invalid payload"}
		if !utf8.Valid(in.Body) {
			return apix.Principal{}, invalid
		}
		if err := v.verify(in.Body, in.Header("Stripe-Signature")); err != nil {
			if errors.Is(err, ErrPayload) {
				return apix.Principal{}, invalid
			}
			return apix.Principal{}, &apix.Error{Status: 400, Reason: refused, Detail: "Invalid signature"}
		}
		var event struct {
			Type string `json:"type"`
			Data struct {
				Object struct {
					Charges   bool `json:"charges_enabled"`
					Submitted bool `json:"details_submitted"`
					Metadata  struct {
						UID string `json:"uid"`
					} `json:"metadata"`
				} `json:"object"`
			} `json:"data"`
		}
		if err := json.Unmarshal(in.Body, &event); err != nil {
			return apix.Principal{}, invalid
		}
		account := event.Data.Object
		if event.Type == "account.updated" && account.Charges && account.Submitted {
			return apix.Principal{Tenant: account.Metadata.UID}, nil
		}
		return apix.Principal{}, nil
	}
}
