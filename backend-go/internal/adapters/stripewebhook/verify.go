// Package stripewebhook authenticates raw webhook bytes locally.
package stripewebhook

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// Verification errors distinguish invalid payloads, bad signatures and stale events.
var (
	ErrSignature = errors.New("stripe: invalid signature")
	ErrExpired   = errors.New("stripe: expired timestamp")
	ErrPayload   = errors.New("stripe: invalid payload")
)

// Verifier binds one endpoint secret, including a separate instance for Connect.
type Verifier struct {
	secret    string
	clock     clock.Clock
	tolerance time.Duration
}

var _ payments.StripeVerifier = (*Verifier)(nil)

// New defaults to the Stripe SDK's five minute tolerance.
func New(secret string, clk clock.Clock, tolerance time.Duration) (*Verifier, error) {
	if secret == "" || clk == nil || tolerance < 0 {
		return nil, errors.New("stripe: invalid configuration")
	}
	if tolerance == 0 {
		tolerance = 5 * time.Minute
	}
	return &Verifier{secret, clk, tolerance}, nil
}

// VerifyStripe accepts any matching v1 during rotation. The Python SDK uses a
// lower timestamp bound only and reads the first t field.
func (v *Verifier) VerifyStripe(ctx context.Context, call apix.Call, body []byte, header string) error {
	if err := call.Err(); err != nil {
		return err
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if len(body) > 1<<20 || len(header) > 8192 {
		return cloudhttp.ErrLimit
	}
	if !utf8.Valid(body) {
		return ErrPayload
	}
	return v.verify(body, header)
}

func (v *Verifier) verify(body []byte, header string) error {
	var stamp string
	var found bool
	var signatures []string
	for part := range strings.SplitSeq(header, ",") {
		key, val, ok := strings.Cut(part, "=")
		if !ok {
			continue
		}
		if key == "t" && !found {
			stamp, found = val, true
		}
		if key == "v1" {
			signatures = append(signatures, val)
		}
	}
	sec, err := strconv.ParseInt(strings.TrimSpace(stamp), 10, 64)
	if err != nil {
		return ErrSignature
	}
	mac := hmac.New(sha256.New, []byte(v.secret))
	mac.Write([]byte(strconv.FormatInt(sec, 10) + "."))
	mac.Write(body)
	expected := []byte(hex.EncodeToString(mac.Sum(nil)))
	for _, sig := range signatures {
		if hmac.Equal(expected, []byte(sig)) {
			if time.Unix(sec, 0).Before(v.clock.Now().Add(-v.tolerance)) {
				return ErrExpired
			}
			if !json.Valid(body) {
				return ErrPayload
			}
			return nil
		}
	}
	return ErrSignature
}
