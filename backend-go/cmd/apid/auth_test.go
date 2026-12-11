package main

import (
	"context"
	"fmt"
	"net/http"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func headerInput(authorization string) apix.Input {
	return apix.Input{Header: func(name string) string {
		if http.CanonicalHeaderKey(name) == "Authorization" {
			return authorization
		}
		return ""
	}}
}

func TestEveryWiredAuthClassHasOneAuthenticator(t *testing.T) {
	t.Parallel()
	env := validEnv()
	env["ADMIN_KEY"] = "test-admin-key-only"
	cfg, err := readConfig(envOf(env))
	if err != nil {
		t.Fatal(err)
	}
	auth, err := authenticators(cfg, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	wired := []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKey, apix.AuthAdminKeyUID}
	if len(auth) != len(wired) {
		t.Fatalf("authenticators has %d entries, wiredAuthClasses %d", len(auth), len(wired))
	}
	for _, class := range wired {
		if auth[class] == nil {
			t.Errorf("%s has no authenticator", class)
		}
		if !slices.Contains(apix.AuthClasses(), class) {
			t.Errorf("%s is not one of the shell's classes", class)
		}
	}
	if auth[apix.AuthAdminKey] != auth[apix.AuthAdminKeyUID] {
		t.Error("the admin classes must share one authenticator")
	}
	// A class the shell verifies itself needs no entry, and must not be given one here.
	for _, class := range []apix.AuthClass{apix.AuthNone, apix.AuthSignedToken} {
		if auth[class] != nil {
			t.Errorf("%s is the shell's own and must not be wired", class)
		}
	}
}

func TestFirebaseUserAnswersAsPythonsUserDependencyDoes(t *testing.T) {
	t.Parallel()
	const uid = "uid-test-1"
	verified := 0
	a := firebaseUser{verify: func(_ context.Context, token string) (string, error) {
		verified++
		switch token {
		case "good":
			return uid, nil
		case "keys-down":
			return "", fmt.Errorf("fetch: %w", firebaseauth.ErrKeysUnavailable)
		case "cancelled":
			return "", context.Canceled
		}
		return "", &firebaseauth.RejectedError{}
	}}
	const mcp = "MCP API keys (omi_mcp_...) only authenticate the MCP endpoints under /v1/mcp/ (for example GET /v1/mcp/memories, " +
		"GET /v1/mcp/conversations) and the MCP server at /v1/mcp/sse. This endpoint requires a Firebase ID token from a signed-in Omi app."
	const dev = "Developer API keys (omi_dev_...) only authenticate the Developer API under /v1/dev/ (for example GET /v1/dev/user/memories). " +
		"This endpoint requires a Firebase ID token from a signed-in Omi app."
	for name, tc := range map[string]struct {
		header string
		status int
		reason apix.Reason
		detail string
		calls  int
	}{
		// backend/utils/other/endpoints.py:346-347
		"no header": {"", 401, apix.ReasonUnauthenticated, detailNoHeader, 0},
		// :348-349: exactly two space-separated parts; the scheme is not checked.
		"one part":         {"good", 401, apix.ReasonUnauthenticated, detailInvalidToken, 0},
		"three parts":      {"Bearer good extra", 401, apix.ReasonUnauthenticated, detailInvalidToken, 0},
		"a doubled space":  {"Bearer  good", 401, apix.ReasonUnauthenticated, detailInvalidToken, 0},
		"any scheme":       {"Token good", 0, "", "", 1},
		"a bearer token":   {"Bearer good", 0, "", "", 1},
		"a refused token":  {"Bearer expired", 401, apix.ReasonUnauthenticated, detailInvalidToken, 1},
		"an MCP key":       {"Bearer omi_mcp_0123", 401, apix.ReasonUnauthenticated, mcp, 0},
		"a developer key":  {"Bearer omi_dev_0123", 401, apix.ReasonUnauthenticated, dev, 0},
		"keys unavailable": {"Bearer keys-down", 503, apix.ReasonAuthUnavailable, "", 1},
		"caller cancelled": {"Bearer cancelled", 503, apix.ReasonAuthUnavailable, "", 1},
	} {
		verified = 0
		principal, refusal := a.Authenticate(t.Context(), apix.AuthFirebaseUser, headerInput(tc.header))
		if verified != tc.calls {
			t.Errorf("%s: the verifier ran %d times, want %d", name, verified, tc.calls)
		}
		if tc.status == 0 {
			if refusal != nil || principal.Class != apix.AuthFirebaseUser || principal.Tenant != uid || principal.Scopes != nil {
				t.Errorf("%s: principal %+v refusal %v", name, principal, refusal)
			}
			continue
		}
		if refusal == nil || refusal.Status != tc.status || refusal.Reason != tc.reason || principal.Tenant != "" || principal.Class != "" {
			t.Errorf("%s: principal %+v refusal %+v", name, principal, refusal)
			continue
		}
		if tc.detail != "" && refusal.Detail != tc.detail {
			t.Errorf("%s: detail %q, want %q", name, refusal.Detail, tc.detail)
		}
		if tc.status == http.StatusServiceUnavailable && refusal.Header["Retry-After"] != "1" {
			t.Errorf("%s: an authenticator that could not decide must be retryable: %+v", name, refusal)
		}
	}
}
