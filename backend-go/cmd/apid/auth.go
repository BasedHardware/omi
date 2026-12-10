package main

import (
	"context"
	"errors"
	"net/http"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// authenticators builds the one authenticator per mechanism that apid wires. A route whose
// Policy names a class with no entry here does not mount (apix.Server.Mount), so a class is
// added in this function or it cannot serve.
//
// Wired today: AuthFirebaseUser. The admin-key comparer (AuthAdminKey, AuthAdminKeyUID) and
// the internal OIDC verifier (AuthInternalOIDC) live in apix and are added here when that
// package exports them; the key-based classes (developer API, MCP, support) are the ports of
// the units that own those keys.
func authenticators(cfg config, c clock.Clock) (apix.Authenticators, error) {
	verifier, err := firebaseauth.New(firebaseauth.Config{
		ProjectID:  cfg.firebaseProject,
		HTTPClient: &http.Client{Timeout: firebaseKeyFetchBudget},
		Clock:      c,
	})
	if err != nil {
		return nil, err
	}
	auth := make(apix.Authenticators)
	for _, class := range apix.AuthClasses() {
		switch class {
		case apix.AuthFirebaseUser:
			auth[class] = firebaseUser{verify: verifier.Verify}
		case apix.AuthNone, apix.AuthAdminKeyUID, apix.AuthDevAPIKey, apix.AuthMCPKey, apix.AuthMCPOAuth,
			apix.AuthAdminKey, apix.AuthInternalOIDC, apix.AuthSupportCaller, apix.AuthSignedToken:
			// Not wired: a route whose policy names only these classes does not mount.
		}
	}
	return auth, nil
}

// wiredAuthClasses lists the classes authenticators fills in.
func wiredAuthClasses() []apix.AuthClass {
	return []apix.AuthClass{apix.AuthFirebaseUser}
}

// firebaseUser authenticates a Firebase ID token, as Python's user dependency does
// (backend/utils/other/endpoints.py:339-360): it identifies the caller and does nothing
// else. The deletion gate, the rate limit and every fence after it are the shell's.
type firebaseUser struct {
	// verify returns the uid, a *firebaseauth.RejectedError, or an error wrapping
	// firebaseauth.ErrKeysUnavailable.
	verify func(ctx context.Context, token string) (string, error)
}

const (
	detailNoHeader     = "Authorization header not found"
	detailInvalidToken = "Invalid authorization token"

	// The other key families, and what each authenticates (backend/utils/api_key_families.py).
	mcpKeyPrefix = "omi_mcp_"
	devKeyPrefix = "omi_dev_"
	mcpKeyUsage  = "MCP API keys (omi_mcp_...) only authenticate the MCP endpoints under /v1/mcp/ " +
		"(for example GET /v1/mcp/memories, GET /v1/mcp/conversations) and the MCP server at /v1/mcp/sse"
	devKeyUsage = "Developer API keys (omi_dev_...) only authenticate the Developer API under /v1/dev/ " +
		"(for example GET /v1/dev/user/memories)"
	firebaseExpected = "This endpoint requires a Firebase ID token from a signed-in Omi app"
)

func (a firebaseUser) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	header := in.Header("Authorization")
	if header == "" {
		return apix.Principal{}, unauthenticated(detailNoHeader)
	}
	// Python splits on a single space and requires two parts; it does not check the scheme.
	parts := strings.Split(header, " ")
	if len(parts) != 2 {
		return apix.Principal{}, unauthenticated(detailInvalidToken)
	}
	token := parts[1]
	if detail := wrongKeyFamily(token); detail != "" {
		return apix.Principal{}, unauthenticated(detail)
	}
	uid, err := a.verify(ctx, token)
	switch {
	case err == nil:
		return apix.Principal{Class: apix.AuthFirebaseUser, Tenant: uid}, nil
	case errors.Is(err, firebaseauth.ErrKeysUnavailable), errors.Is(err, context.Canceled), errors.Is(err, context.DeadlineExceeded):
		// The verifier could not decide. Refuse as retryable; never accept, and never tell
		// a caller with a good token that the token is invalid.
		return apix.Principal{}, &apix.Error{
			Status: http.StatusServiceUnavailable, Reason: apix.ReasonAuthUnavailable,
			Detail: map[string]any{"code": "auth_unavailable", "retryable": true},
			Header: map[string]string{"Retry-After": "1"},
		}
	default:
		// A *firebaseauth.RejectedError, or anything else the verifier did not accept.
		return apix.Principal{}, unauthenticated(detailInvalidToken)
	}
}

func unauthenticated(detail string) *apix.Error {
	return &apix.Error{Status: http.StatusUnauthorized, Reason: apix.ReasonUnauthenticated, Detail: detail}
}

// wrongKeyFamily returns the 401 detail for an API key of another family presented where a
// Firebase token is required, or "" (wrong_key_family_detail in api_key_families.py).
func wrongKeyFamily(token string) string {
	switch {
	case strings.HasPrefix(token, mcpKeyPrefix):
		return mcpKeyUsage + ". " + firebaseExpected + "."
	case strings.HasPrefix(token, devKeyPrefix):
		return devKeyUsage + ". " + firebaseExpected + "."
	}
	return ""
}
