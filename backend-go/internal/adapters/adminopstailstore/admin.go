package adminopstailstore

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Admin authenticates only operator routes. It never accepts a tenant override.
type Admin struct{ Key string }

// Authenticate records which header authenticated so memory credentials cannot
// be substituted for a missing X-Admin-Key or vice versa.
func (a Admin) Authenticate(_ context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	scopes := []string{}
	for _, name := range []string{"Secret-Key", "X-Admin-Key"} {
		values := in.HeaderValues(name)
		if len(values) == 1 && a.Key != "" && subtle.ConstantTimeCompare([]byte(values[0]), []byte(a.Key)) == 1 {
			scopes = append(scopes, name)
		}
	}
	if class != apix.AuthAdminKey || len(scopes) == 0 {
		return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Invalid admin key"}
	}
	digest := sha256.Sum256([]byte(a.Key))
	return apix.Principal{Class: class, RateKey: "admin:" + hex.EncodeToString(digest[:4]), Scopes: scopes}, nil
}
