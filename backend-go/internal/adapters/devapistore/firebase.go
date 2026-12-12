package devapistore

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ErrFirebaseUnavailable is returned by a verifier unable to decide whether a token is valid.
var ErrFirebaseUnavailable = errors.New("firebase verification unavailable")

// FirebaseBearer adapts the Firebase verifier to the key inventory's bearer contract.
type FirebaseBearer func(context.Context, string) (string, error)

// Authenticate applies the key inventory's refusal shape before the shared deletion gate.
func (verify FirebaseBearer) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	scheme, token, _ := strings.Cut(in.Header("Authorization"), " ")
	if scheme == "" || token == "" {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Not authenticated"}
	}
	if !strings.EqualFold(scheme, "Bearer") {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Invalid authentication credentials"}
	}
	uid, err := verify(ctx, token)
	if errors.Is(err, ErrFirebaseUnavailable) {
		return apix.Principal{}, &apix.Error{
			Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "Authentication temporarily unavailable. Try again shortly.",
			Header: map[string]string{"Retry-After": "1"},
		}
	}
	if err != nil || uid == "" {
		return apix.Principal{}, unauthenticated("Invalid authentication credentials")
	}
	return apix.Principal{Class: apix.AuthFirebaseUser, Tenant: uid}, nil
}
