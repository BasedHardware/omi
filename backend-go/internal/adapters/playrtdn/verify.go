// Package playrtdn verifies the Google identity of a Pub/Sub push.
package playrtdn

import (
	"context"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"net/http"
	"strings"

	jose "github.com/go-jose/go-jose/v4"

	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// ErrIdentity covers untrusted signatures, timestamps and claims.
var ErrIdentity = errors.New("playrtdn: invalid push identity")

// Verifier fetches Google signing keys only from the configured JWKS endpoint.
type Verifier struct {
	keys              *cloudhttp.Client
	clock             clock.Clock
	audience, account string
}

var _ payments.PushVerifier = (*Verifier)(nil)

// New takes a full JWKS URL, normally Google's OAuth v3 certs endpoint.
func New(endpoint cloudhttp.Config, clk clock.Clock, audience, account string) (*Verifier, error) {
	if clk == nil || strings.TrimSpace(audience) == "" || strings.TrimSpace(account) == "" {
		return nil, errors.New("playrtdn: missing configuration")
	}
	keys, err := cloudhttp.New(endpoint)
	if err != nil {
		return nil, err
	}
	return &Verifier{keys, clk, audience, account}, nil
}

// VerifyPush authenticates the exact bearer scheme and configured push service account.
func (v *Verifier) VerifyPush(ctx context.Context, call apix.Call, authorization string) error {
	if err := call.Err(); err != nil {
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if len(authorization) > 16384 {
		return cloudhttp.ErrLimit
	}
	raw, ok := strings.CutPrefix(authorization, "Bearer ")
	if !ok || strings.ContainsAny(raw, " \t\n\r") {
		return ErrIdentity
	}
	sig, err := jose.ParseSignedCompact(raw, []jose.SignatureAlgorithm{jose.RS256})
	if err != nil || len(sig.Signatures) != 1 {
		return ErrIdentity
	}
	kid := sig.Signatures[0].Protected.KeyID
	if kid == "" {
		return ErrIdentity
	}
	data, err := v.keys.Do(ctx, cloudhttp.Request{Method: http.MethodGet, Limit: 65536})
	if err != nil {
		return err
	}
	var keys jose.JSONWebKeySet
	if json.Unmarshal(data, &keys) != nil {
		return ErrIdentity
	}
	matches := keys.Key(kid)
	if len(matches) != 1 {
		return ErrIdentity
	}
	key := matches[0]
	pub, ok := key.Key.(*rsa.PublicKey)
	if !ok || pub.N.BitLen() < 2048 || (key.Use != "" && key.Use != "sig") || (key.Algorithm != "" && key.Algorithm != "RS256") {
		return ErrIdentity
	}
	payload, err := sig.Verify(pub)
	if err != nil {
		return ErrIdentity
	}
	return v.claims(payload)
}

func (v *Verifier) claims(data []byte) error {
	var claims struct {
		Issuer   string `json:"iss"`
		Audience string `json:"aud"`
		Email    string `json:"email"`
		Verified bool   `json:"email_verified"`
		Issued   int64  `json:"iat"`
		Expires  int64  `json:"exp"`
	}
	if json.Unmarshal(data, &claims) != nil {
		return ErrIdentity
	}
	now := v.clock.Now().Unix()
	if claims.Issued <= 0 || claims.Issued > now || claims.Expires < now {
		return ErrIdentity
	}
	if claims.Issuer != "accounts.google.com" && claims.Issuer != "https://accounts.google.com" {
		return ErrIdentity
	}
	if claims.Audience != v.audience || !claims.Verified || claims.Email != v.account {
		return ErrIdentity
	}
	return nil
}
