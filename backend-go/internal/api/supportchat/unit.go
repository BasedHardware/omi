// Package supportchat signs the token that identifies the caller to support chat.
package supportchat

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	unavailable apix.Reason = "support_chat_token_unavailable"

	lifetime = time.Hour
	// header is PyJWT's JOSE header for HS256, byte for byte.
	header = `{"alg":"HS256","typ":"JWT"}`
)

// claims holds all Intercom needs. It would store any other claim as an attribute of the person.
type claims struct {
	UserID  string `json:"user_id"`
	Expires int64  `json:"exp"`
}

type response struct {
	Token     string `json:"token"`
	UserID    string `json:"user_id"`
	ExpiresIn int64  `json:"expires_in"`
}

// Reasons lists the refusals this unit declares.
func Reasons() []apix.Reason { return []apix.Reason{unavailable} }

// Unit binds the token route. A blank secret answers 404, and the app opens chat without a token.
func Unit(secret string, clk clock.Clock) apix.Unit {
	key := []byte(strings.TrimSpace(secret))
	policy := apix.FirstPartyReadPolicy(apix.DomainUserProfile, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	policy.AuthActivity = apix.AuthWithActivityHooks
	// A rejected provider key must not keep someone from being recognized by Support.
	policy.BYOK = apix.BYOKRecovery
	return apix.Unit{Name: "support-chat", Reasons: Reasons(), Routes: []apix.Route{{
		Method: "POST", Pattern: "/v1/users/support-chat-token", Policy: policy,
		Handle: apix.NoInputJSON(func(_ context.Context, call apix.Call) (response, error) {
			if len(key) == 0 {
				return response{}, &apix.Error{Status: 404, Reason: unavailable, Detail: "Support chat token unavailable"}
			}
			token, err := sign(key, claims{UserID: call.Tenant(), Expires: clk.Now().Add(lifetime).Unix()})
			if err != nil {
				return response{}, err
			}
			return response{Token: token, UserID: call.Tenant(), ExpiresIn: int64(lifetime / time.Second)}, nil
		}),
	}}}
}

func sign(key []byte, c claims) (string, error) {
	payload, err := json.Marshal(c)
	if err != nil {
		return "", err
	}
	signed := base64.RawURLEncoding.EncodeToString([]byte(header)) + "." + base64.RawURLEncoding.EncodeToString(payload)
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(signed))
	return signed + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil)), nil
}
