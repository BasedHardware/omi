package apix

import (
	"context"
	"crypto/subtle"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// minAdminKey is the shortest admin key the shell accepts. Python only warns below 16
// characters (backend/utils/other/endpoints.py:181-182); here it does not start.
const minAdminKey = 16

// AdminKey is the one comparer for the shared admin key. It authenticates two classes:
//
//   - AuthAdminKey: the key in the secret-key or X-Admin-Key header, a service principal
//     with no tenant (backend/utils/admin_key.py:7-14).
//   - AuthAdminKeyUID: "Authorization: <scheme> <key><uid>", a user principal for that uid
//     (backend/utils/other/endpoints.py:170-188). It is first-party tooling's way in, and
//     the parity harness's test principal.
//
// Both comparisons take time independent of where the candidate differs.
type AdminKey struct {
	key           []byte
	impersonation bool
}

// NewAdminKey returns the comparer. impersonation is Python's ADMIN_KEY_AUTH_ENABLED: when
// false, the "<key><uid>" form is refused and only the header form works.
func NewAdminKey(key string, impersonation bool) (*AdminKey, error) {
	if len(key) < minAdminKey {
		return nil, errors.New("apix: the admin key must be at least 16 bytes")
	}
	return &AdminKey{key: []byte(key), impersonation: impersonation}, nil
}

// Authenticate implements Authenticator for AuthAdminKey and AuthAdminKeyUID.
func (a *AdminKey) Authenticate(_ context.Context, class AuthClass, in Input) (Principal, *Error) {
	switch class {
	case AuthAdminKey:
		presented, sentX := in.Header("Secret-Key"), false
		if x := in.Header("X-Admin-Key"); x != "" {
			presented, sentX = x, true
		}
		if presented == "" || subtle.ConstantTimeCompare([]byte(presented), a.key) != 1 {
			return Principal{}, errorFrom(rules.AdminRefused(sentX))
		}
		return Principal{Class: AuthAdminKey}, nil
	case AuthAdminKeyUID:
		return a.impersonate(in.Header("Authorization"))
	case AuthNone, AuthFirebaseUser, AuthDevAPIKey, AuthMCPKey, AuthMCPOAuth, AuthInternalOIDC,
		AuthSupportCaller, AuthSignedToken:
	}
	return Principal{}, errorFrom(rules.InvalidAuthorization())
}

func (a *AdminKey) impersonate(header string) (Principal, *Error) {
	token, problem := rules.Bearer(header)
	switch problem {
	case rules.BearerMissing:
		return Principal{}, errorFrom(rules.MissingAuthorization())
	case rules.BearerMalformed:
		return Principal{}, errorFrom(rules.InvalidAuthorization())
	case rules.BearerOK:
	}
	// Compare a candidate of the key's own length even when the token is shorter, so the
	// time taken does not depend on the token.
	candidate := make([]byte, len(a.key))
	copy(candidate, token)
	matches := subtle.ConstantTimeCompare(candidate, a.key) == 1
	if !a.impersonation || !matches || len(token) <= len(a.key) {
		return Principal{}, errorFrom(rules.InvalidAuthorization())
	}
	return Principal{Class: AuthAdminKeyUID, Tenant: token[len(a.key):]}, nil
}
