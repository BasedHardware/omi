package adminopstailstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// SupportCaller is for the isolated IAM service only. Callers is the resolved
// service-account allowlist. An empty list disables the service.
type SupportCaller struct {
	Audience string
	Callers  []string
	Validate apix.TokenValidator
}

// Authenticate verifies the service account independently of Cloud Run IAM.
func (a SupportCaller) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	audience := strings.TrimSpace(a.Audience)
	if audience == "" || len(a.Callers) == 0 || a.Validate == nil {
		return apix.Principal{}, &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "Support API authentication is not configured"}
	}
	bad := &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Invalid support authentication"}
	parts := strings.Fields(in.Header("Authorization"))
	if class != apix.AuthSupportCaller || len(parts) != 2 || !strings.EqualFold(parts[0], "bearer") {
		return apix.Principal{}, bad
	}
	token, err := a.Validate(ctx, parts[1], audience)
	if err != nil || token == nil || token.Audience != audience || (token.Issuer != "accounts.google.com" && token.Issuer != "https://accounts.google.com") {
		return apix.Principal{}, bad
	}
	email, isText := token.Claims["email"].(string)
	email = strings.ToLower(email)
	verified, isBool := token.Claims["email_verified"].(bool)
	if isText && isBool && email != "" && verified {
		for _, caller := range a.Callers {
			if email == strings.ToLower(strings.TrimSpace(caller)) {
				return apix.Principal{Class: class, RateKey: email}, nil
			}
		}
	}
	return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Support access denied"}
}
