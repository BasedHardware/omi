package playrtdn

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	jose "github.com/go-jose/go-jose/v4"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func push(t *testing.T, key *rsa.PrivateKey, override map[string]any) string {
	t.Helper()
	claims := map[string]any{"iss": "https://accounts.google.com", "aud": "aud", "iat": 990, "exp": 1010, "email": "push@test", "email_verified": true}
	maps.Copy(claims, override)
	data, err := json.Marshal(claims)
	if err != nil {
		t.Fatal(err)
	}
	opts := new(jose.SignerOptions).WithHeader("kid", "public")
	signer, err := jose.NewSigner(jose.SigningKey{Algorithm: jose.RS256, Key: key}, opts)
	if err != nil {
		t.Fatal(err)
	}
	signed, err := signer.Sign(data)
	if err != nil {
		t.Fatal(err)
	}
	token, err := signed.CompactSerialize()
	if err != nil {
		t.Fatal(err)
	}
	return "Bearer " + token
}

func TestPushIdentity(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/large" {
			http.Error(w, strings.Repeat("x", 65536), http.StatusOK)
			return
		}
		if r.Header.Get("Authorization") != "" {
			t.Error("forwarded credentials")
		}
		if e := json.NewEncoder(w).Encode(jose.JSONWebKeySet{Keys: []jose.JSONWebKey{{Key: &key.PublicKey, KeyID: "public", Algorithm: "RS256"}}}); e != nil {
			t.Error(e)
		}
	}))
	defer server.Close()
	cfg := cloudhttp.Config{HTTP: server.Client(), BaseURL: server.URL, Timeout: 3 * time.Second}
	clk := clock.Fixed{T: time.Unix(1000, 0)}
	v, err := New(cfg, clk, "aud", "push@test")
	if err != nil {
		t.Fatal(err)
	}
	token := push(t, key, nil)
	if err = v.VerifyPush(ctx, call, token); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []map[string]any{{"aud": "wrong"}, {"email_verified": false}, {"email": "other"}, {"exp": 999}, {"iat": 1001}, {"iss": "other"}} {
		if err = v.VerifyPush(ctx, call, push(t, key, bad)); !errors.Is(err, ErrIdentity) {
			t.Fatal(bad, err)
		}
	}
	other, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	if err = v.VerifyPush(ctx, call, push(t, other, nil)); !errors.Is(err, ErrIdentity) {
		t.Fatal(err)
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if err = v.VerifyPush(stopped, call, token); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	cfg.BaseURL += "/large"
	large, err := New(cfg, clk, "aud", "push@test")
	if err != nil {
		t.Fatal(err)
	}
	if err = large.VerifyPush(ctx, call, token); !errors.Is(err, cloudhttp.ErrLimit) {
		t.Fatal(err)
	}
}
