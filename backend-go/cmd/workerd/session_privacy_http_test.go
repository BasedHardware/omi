package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

func TestSessionPrivacyUsesComputeAudienceAndSubject(t *testing.T) {
	mux := http.NewServeMux()
	validate := func(_ context.Context, token, audience string) (*idtoken.Payload, error) {
		if audience != "worker-audience" {
			t.Fatalf("audience = %q", audience)
		}
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: token}, nil
	}
	auth := batchComputeEndpoint{caller: authorizeBatchCompute(validate, "worker-audience", "trusted")}
	registerSessionPrivacy(mux, auth, sessionprivacy.Store{})
	for _, tc := range []struct {
		token string
		want  int
	}{{"", 401}, {"other", 403}, {"trusted", 400}} {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath, strings.NewReader(`{"version":1}`))
		if tc.token != "" {
			r.Header.Set("Authorization", "Bearer "+tc.token)
		}
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != tc.want {
			t.Errorf("token %q got %d, want %d", tc.token, w.Code, tc.want)
		}
	}
}
