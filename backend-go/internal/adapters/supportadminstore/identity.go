// Package supportadminstore implements the staged operator unit's custody and read ports.
package supportadminstore

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"errors"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// FirebaseTokens verifies signature, project, issuer and exp/iat/auth_time. The
// admin method must also refuse disabled or revoked credentials.
type FirebaseTokens interface {
	VerifySupportToken(context.Context, string) (string, error)
	VerifyUnrevokedAdminToken(context.Context, string) (string, error)
}

// Roles reads the caller's current authorization from the pinned store.
type Roles interface {
	SupportAccess(context.Context, string, time.Time) (bool, error)
	IsAdmin(context.Context, string) (bool, error)
}

// Identity binds separate authenticators to one isolated apix draft. The
// request-local slot is the bridge until apix carries Operator on Principal.
type Identity struct {
	randomKey [32]byte
	adminMAC  [32]byte
	adminID   string
	tokens    FirebaseTokens
	roles     Roles
	clock     clock.Clock
}

// NewIdentity builds a process-local verifier. A blank or short admin key
// disables the admin mechanism.
func NewIdentity(key, id string, tokens FirebaseTokens, roles Roles, c clock.Clock) (*Identity, error) {
	auth := &Identity{tokens: tokens, roles: roles, clock: c}
	if len(key) < 16 {
		return auth, nil
	}
	if !singleLine(key, 1024) || !singleLine(id, 64) || strings.Contains(id, "@") {
		return nil, errors.New("supportadmin: invalid admin key configuration")
	}
	if _, err := rand.Read(auth.randomKey[:]); err != nil {
		return nil, err
	}
	auth.adminID = id
	auth.adminMAC = auth.mac(key)
	return auth, nil
}

func (a *Identity) mac(key string) [32]byte {
	mac := hmac.New(sha256.New, a.randomKey[:])
	_, _ = mac.Write([]byte(key))
	var result [32]byte
	mac.Sum(result[:0])
	return result
}

// AdminConfigured reports whether the dedicated admin authenticator can mount.
func (a *Identity) AdminConfigured() bool { return a.adminID != "" }

// Authenticators returns only configured draft mechanisms. Install these in the
// isolated draft shell, as existing apix admin routes use a different contract.
func (a *Identity) Authenticators() apix.Authenticators {
	classes := make(apix.Authenticators)
	if a.AdminConfigured() {
		classes[apix.AuthAdminKey] = a
	}
	if a.tokens != nil && a.roles != nil && a.clock != nil {
		classes[apix.AuthFirebaseUser] = SupportAuth{Verify: a.tokens.VerifySupportToken, Roles: a.roles, Clock: a.clock}
	}
	return classes
}

type identityKey struct{}

type identitySlot struct {
	source    *Identity
	class     apix.AuthClass
	value     supportadmin.Operator
	assertion string
}

// Bind isolates the authenticated operator to the current apix request.
func (a *Identity) Bind(ctx context.Context) context.Context {
	return context.WithValue(ctx, identityKey{}, &identitySlot{source: a})
}

// Operator reads the slot only for the matching authenticated mechanism.
func (a *Identity) Operator(ctx context.Context, call apix.Call, verifyAdmin bool) (supportadmin.Operator, bool) {
	slot, ok := ctx.Value(identityKey{}).(*identitySlot)
	if !ok || slot.source != a || call.Err() != nil || slot.class != call.Principal().Class {
		return supportadmin.Operator{}, false
	}
	operator := slot.value
	if verifyAdmin && slot.class == apix.AuthAdminKey {
		operator.ActorVerified = a.verifyActor(ctx, operator.Actor, slot.assertion)
	}
	return operator, operator.Actor != ""
}

// Authenticate never places an operator uid in the apix tenant principal.
func (a *Identity) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	slot, ok := ctx.Value(identityKey{}).(*identitySlot)
	if !ok || slot.source != a {
		return apix.Principal{}, authError(503, apix.ReasonAuthUnavailable, "Support authorization unavailable")
	}
	*slot = identitySlot{source: a}
	var op supportadmin.Operator
	var refusal *apix.Error
	switch class {
	case apix.AuthAdminKey:
		op, refusal = a.admin(in)
		slot.assertion = in.Header("X-Admin-Assertion")
	case apix.AuthSupportCaller, apix.AuthNone, apix.AuthFirebaseUser, apix.AuthAdminKeyUID, apix.AuthDevAPIKey,
		apix.AuthMCPKey, apix.AuthMCPOAuth, apix.AuthInternalOIDC, apix.AuthSignedToken:
		fallthrough
	default:
		return apix.Principal{}, authError(403, apix.ReasonForbidden, "Support access denied")
	}
	if refusal == nil {
		slot.class, slot.value = class, op
	}
	return apix.Principal{Class: class}, refusal
}

func (a *Identity) admin(in apix.Input) (supportadmin.Operator, *apix.Error) {
	key := in.Header("X-Admin-Key")
	rejected := authError(403, apix.ReasonForbidden, "Invalid admin key")
	if a.AdminConfigured() && len(in.HeaderValues("X-Admin-Key")) == 0 {
		return supportadmin.Operator{}, apix.Invalid(apix.Issue{Loc: []any{"header", "X-Admin-Key"}, Type: "missing", Msg: "Field required"})
	}
	if !a.AdminConfigured() || len(in.HeaderValues("X-Admin-Key")) != 1 || len(key) > 1024 {
		return supportadmin.Operator{}, rejected
	}
	presented := a.mac(key)
	if subtle.ConstantTimeCompare(presented[:], a.adminMAC[:]) != 1 {
		return supportadmin.Operator{}, rejected
	}
	actor := in.Header("X-Admin-User")
	if len(in.HeaderValues("X-Admin-User")) != 1 || len(in.HeaderValues("X-Admin-Assertion")) > 1 || !singleLine(actor, 64) || actor == "unattributed" || strings.Contains(actor, "@") {
		return supportadmin.Operator{}, authError(403, apix.ReasonForbidden, "operator_required")
	}
	return supportadmin.Operator{Mechanism: supportadmin.AdminKey, Principal: "admin_key:" + a.adminID, Actor: actor}, nil
}

func (a *Identity) verifyActor(ctx context.Context, actor, assertion string) bool {
	if a.tokens == nil || a.roles == nil || assertion == "" || len(assertion) > 8192 {
		return false
	}
	if uid, err := a.tokens.VerifyUnrevokedAdminToken(ctx, assertion); err == nil && uid == actor {
		if _, valid := supportadmin.ParseTarget(uid); valid {
			allowed, err := a.roles.IsAdmin(ctx, uid)
			return err == nil && allowed
		}
	}
	return false
}

// SupportAuth verifies Firebase credentials and rechecks the pinned role on every request.
type SupportAuth struct {
	Firebase apix.Authenticator
	Verify   func(context.Context, string) (string, error)
	Roles    Roles
	Clock    clock.Clock
}

// Authenticate keeps the support actor distinct from the resolved customer.
func (a SupportAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	support := in.URLPath == "/v1/support/lookup" || in.URLPath == "/v1/support/trace"
	if !support && a.Firebase != nil {
		return a.Firebase.Authenticate(ctx, class, in)
	}
	parts := strings.Fields(in.Header("Authorization"))
	bad := authError(401, apix.ReasonUnauthenticated, "Invalid support authentication")
	if class != apix.AuthFirebaseUser || len(in.HeaderValues("Authorization")) != 1 || len(parts) != 2 || !strings.EqualFold(parts[0], "bearer") {
		return apix.Principal{}, bad
	}
	if a.Verify == nil || a.Roles == nil || a.Clock == nil {
		return apix.Principal{}, authError(503, apix.ReasonAuthUnavailable, "Support authorization unavailable")
	}
	uid, err := a.Verify(ctx, parts[1])
	if _, valid := supportadmin.ParseTarget(uid); err != nil || !valid {
		return apix.Principal{}, bad
	}
	if !support {
		return apix.Principal{Class: class, Tenant: uid}, nil
	}
	allowed, err := a.Roles.SupportAccess(ctx, uid, a.Clock.Now())
	if err != nil {
		return apix.Principal{}, authError(503, apix.ReasonAuthUnavailable, "Support authorization unavailable")
	}
	if !allowed {
		return apix.Principal{}, authError(403, apix.ReasonForbidden, "Support access denied")
	}
	return apix.Principal{Class: class, Tenant: uid, RateKey: uid}, nil
}

func authError(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

func singleLine(value string, maxBytes int) bool {
	return len(value) <= maxBytes && strings.TrimSpace(value) != "" && utf8.ValidString(value) &&
		!strings.ContainsFunc(value, func(r rune) bool { return unicode.IsControl(r) || r == '\u2028' || r == '\u2029' })
}

// FairUseAdmin restricts dashboard requests to Python's required header.
type FairUseAdmin struct{ apix.Authenticator }

// Authenticate delegates key verification and auditing to the shell.
func (a FairUseAdmin) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if !strings.HasPrefix(in.URLPath, "/v1/admin/fair-use/") {
		return a.Authenticator.Authenticate(ctx, class, in)
	}
	values := in.HeaderValues("X-Admin-Key")
	if len(values) == 0 {
		return apix.Principal{}, supportadmin.MissingFairUseKey(in)
	}
	if len(values) == 1 && values[0] != "" {
		if p, err := a.Authenticator.Authenticate(ctx, class, in); err == nil {
			p.Scopes = []string{"X-Admin-Key"}
			return p, nil
		}
	}
	return apix.Principal{}, authError(403, apix.ReasonForbidden, "Invalid admin key")
}
