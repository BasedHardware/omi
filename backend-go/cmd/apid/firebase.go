package main

import (
	"context"
	"errors"
	"net/http"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type firebaseVerifier struct{ v *firebaseauth.Verifier }

func (f firebaseVerifier) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if in.URLPath == "/v1/dev/keys" || in.URLPath == "/v1/mcp/keys" ||
		strings.HasPrefix(in.URLPath, "/v1/dev/keys/") || strings.HasPrefix(in.URLPath, "/v1/mcp/keys/") {
		return f.inventory(ctx, in)
	}
	authorization := in.Header("Authorization")
	if authorization == "" {
		return apix.Principal{}, &apix.Error{Status: http.StatusUnauthorized, Reason: apix.ReasonUnauthenticated, Detail: "Authorization header not found"}
	}
	scheme, token, ok := strings.Cut(authorization, " ")
	if len(in.HeaderValues("Authorization")) == 1 && ok && strings.EqualFold(scheme, "Bearer") && token != "" {
		uid, err := f.v.Verify(ctx, token)
		if err == nil {
			return apix.Principal{Tenant: uid}, nil
		}
		if errors.Is(err, firebaseauth.ErrKeysUnavailable) {
			return apix.Principal{}, &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "Authorization temporarily unavailable"}
		}
	}
	return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Invalid authorization token"}
}

func (f firebaseVerifier) inventory(ctx context.Context, in apix.Input) (apix.Principal, *apix.Error) {
	verify := devapistore.FirebaseBearer(func(ctx context.Context, token string) (string, error) {
		uid, err := f.v.Verify(ctx, token)
		if errors.Is(err, firebaseauth.ErrKeysUnavailable) {
			return "", devapistore.ErrFirebaseUnavailable
		}
		return uid, err
	})
	return verify.Authenticate(ctx, apix.AuthFirebaseUser, in)
}
