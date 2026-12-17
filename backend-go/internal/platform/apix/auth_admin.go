package apix

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"errors"
	"log/slog"
	"net"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// minAdminKey is the shortest admin key the shell accepts. Python only warns below 16
// characters (backend/utils/other/endpoints.py:181-182); here it does not start.
const minAdminKey = 16

// Audit fields are bounded so a hostile header cannot inflate a log record.
const (
	auditUserAgentMax    = 128
	auditAdminUserMax    = 128
	auditAddressMax      = 64
	auditForwardedForMax = 256
	auditPathMax         = 256
	auditUIDMax          = 128
)

// AdminKey is the one comparer for the shared admin key. It authenticates two classes:
//
//   - AuthAdminKey: the key in the secret-key or X-Admin-Key header, a service principal
//     with no tenant (backend/utils/admin_key.py:7-14).
//   - AuthAdminKeyUID: "Authorization: <scheme> <key><uid>", a user principal for that uid
//     (backend/utils/other/endpoints.py:170-188). It is first-party tooling's way in, and
//     the parity harness's test principal.
//
// Both comparisons take time independent of where the candidate differs. Every accepted
// request is written to the audit log with its caller attribution and a fingerprint of
// the key, never the key itself.
type AdminKey struct {
	key           []byte
	impersonation bool
	fingerprint   string
	audit         *slog.Logger
}

// NewAdminKey returns the comparer. impersonation is Python's ADMIN_KEY_AUTH_ENABLED: when
// false, the "<key><uid>" form is refused and only the header form works. Audit records go
// to slog.Default() until WithAuditLogger replaces it.
func NewAdminKey(key string, impersonation bool) (*AdminKey, error) {
	if len(key) < minAdminKey {
		return nil, errors.New("apix: the admin key must be at least 16 bytes")
	}
	sum := sha256.Sum256([]byte(key))
	return &AdminKey{
		key: []byte(key), impersonation: impersonation,
		fingerprint: hex.EncodeToString(sum[:])[:8], audit: slog.Default(),
	}, nil
}

// WithAuditLogger sends audit records to l. Call it before the comparer serves requests.
func (a *AdminKey) WithAuditLogger(l *slog.Logger) *AdminKey {
	if l != nil {
		a.audit = l
	}
	return a
}

// Authenticate implements Authenticator for AuthAdminKey and AuthAdminKeyUID.
func (a *AdminKey) Authenticate(ctx context.Context, class AuthClass, in Input) (Principal, *Error) {
	switch class {
	case AuthAdminKey:
		presented, sentX := in.Header("Secret-Key"), false
		if x := in.Header("X-Admin-Key"); x != "" {
			presented, sentX = x, true
		}
		if presented == "" || subtle.ConstantTimeCompare([]byte(presented), a.key) != 1 {
			return Principal{}, errorFrom(rules.AdminRefused(sentX))
		}
		a.record(ctx, in, "ADMIN_KEY header auth used", "admin_key_header_auth")
		return Principal{Class: AuthAdminKey}, nil
	case AuthAdminKeyUID:
		p, refused := a.impersonate(in.Header("Authorization"))
		if refused == nil {
			a.record(ctx, in, "ADMIN_KEY auth used to impersonate", "admin_key_impersonation",
				slog.String("impersonated_uid", auditText(p.Tenant, auditUIDMax)))
		}
		return p, refused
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

// record writes one audit record for an accepted admin key. It reads only attribution
// headers: never Authorization, Secret-Key or X-Admin-Key.
func (a *AdminKey) record(ctx context.Context, in Input, msg, event string, extra ...slog.Attr) {
	attrs := append([]slog.Attr{
		slog.String("event", event),
		slog.String("auth_surface", "go_apid"),
		slog.String("method", orUnknown(in.Method)),
		slog.String("path", orUnknown(auditText(in.URLPath, auditPathMax))),
		slog.String("client_ip", orUnknown(auditText(auditClientIP(in), auditAddressMax))),
		slog.String("remote_addr", orUnknown(auditText(auditRemoteHost(in.RemoteAddr), auditAddressMax))),
		slog.String("user_agent", orUnknown(auditText(auditHeader(in, "User-Agent"), auditUserAgentMax))),
		slog.String("key_fingerprint", a.fingerprint),
	}, extra...)
	// X-Forwarded-For is client-set: kept as written, apart from client_ip.
	if forwarded := auditText(auditForwardedFor(in), auditForwardedForMax); forwarded != "" {
		attrs = append(attrs, slog.String("forwarded_for", forwarded))
	}
	if user := auditText(auditHeader(in, "X-Admin-User"), auditAdminUserMax); user != "" {
		attrs = append(attrs, slog.String("x_admin_user", user))
	}
	a.audit.LogAttrs(ctx, slog.LevelWarn, msg, attrs...)
}

func auditHeader(in Input, name string) string {
	if in.Header == nil {
		return ""
	}
	return in.Header(name)
}

// auditClientIP is the trusted-hop client address the pipeline resolved, else the socket
// peer's host. It never takes an X-Forwarded-For entry the pipeline did not trust.
func auditClientIP(in Input) string {
	if in.ClientIP != "" {
		return in.ClientIP
	}
	return auditRemoteHost(in.RemoteAddr)
}

// auditForwardedFor is every X-Forwarded-For value in receipt order, as the client sent it.
func auditForwardedFor(in Input) string {
	if in.HeaderValues != nil {
		return strings.Join(in.HeaderValues("X-Forwarded-For"), ", ")
	}
	return auditHeader(in, "X-Forwarded-For")
}

// auditRemoteHost is the socket peer's host without its port.
func auditRemoteHost(addr string) string {
	if host, _, err := net.SplitHostPort(addr); err == nil {
		return host
	}
	return addr
}

// auditText trims s, drops control characters so a record stays one line, and keeps at
// most limit bytes without splitting a rune.
func auditText(s string, limit int) string {
	s = strings.TrimSpace(strings.Map(func(r rune) rune {
		if r < 0x20 || r == 0x7f {
			return -1
		}
		return r
	}, s))
	if len(s) <= limit {
		return s
	}
	cut := limit
	for cut > 0 && !utf8.RuneStart(s[cut]) {
		cut--
	}
	return s[:cut]
}

func orUnknown(s string) string {
	if s == "" {
		return "unknown"
	}
	return s
}
