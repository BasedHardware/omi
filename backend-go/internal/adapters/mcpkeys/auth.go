package mcpkeys

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"regexp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	bearerPrefix = "Bearer "
	mcpPrefix    = "omi_mcp_"
	defaultApp   = "mcp-api"
	wrongFamily  = "Developer API keys (omi_dev_...) only authenticate the Developer API under /v1/dev/ (for example GET /v1/dev/user/memories). This endpoint requires an MCP API key (Settings -> Developer -> MCP -> Create Key)."
)

var (
	secretShape = regexp.MustCompile(`^omi_mcp_[0-9a-f]{32}$`)
	rawKeyText  = regexp.MustCompile(`omi_(mcp|dev)_[0-9a-f]{32}`)
	appShape    = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$`)
)

// Authenticate validates the bearer and resolves read-only authority.
func (a *Authenticator) Authenticate(ctx context.Context, in apix.Input) (Identity, *apix.Error) {
	bearer, ok := strings.CutPrefix(in.Header("Authorization"), bearerPrefix)
	switch {
	case !ok:
		return Identity{}, unauthenticated("Missing or invalid Authorization header. Must be 'Bearer API_KEY'")
	case strings.HasPrefix(bearer, "omi_dev_"):
		return Identity{}, unauthenticated(wrongFamily)
	case !secretShape.MatchString(bearer):
		return Identity{}, unauthenticated("Malformed MCP API key. Expected omi_mcp_ followed by 32 hexadecimal characters; copy the full secret, not the displayed key prefix.")
	}
	lookup := sha256.Sum256([]byte(bearer[len(mcpPrefix):]))
	return a.lookup(ctx, hex.EncodeToString(lookup[:]))
}

func (a *Authenticator) lookup(ctx context.Context, hash string) (Identity, *apix.Error) {
	marker := a.marker(ctx, hash)
	if marker == revoked {
		return Identity{}, mcprest.UnknownKey()
	}
	unknown := marker == unknownMarker
	fill := !unknown
	if fill {
		cached, readable := a.cached(ctx, hash)
		fill = readable
		if cached.Key.ID != "" {
			switch a.marker(ctx, hash) {
			case revoked:
				return Identity{}, mcprest.UnknownKey()
			case active:
				return cached, nil
			case unknownMarker:
				unknown, fill = true, false
			}
		}
	}
	return a.authoritative(ctx, hash, fill, unknown)
}

func (a *Authenticator) authoritative(ctx context.Context, hash string, fill, unknown bool) (Identity, *apix.Error) {
	if a.cfg.Docs == nil {
		return Identity{}, mcprest.AuthUnavailable()
	}
	lookup, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	id, doc, found, err := a.cfg.Docs.FindByHash(lookup, hash)
	if err != nil {
		return Identity{}, mcprest.AuthUnavailable()
	}
	if !found {
		return Identity{}, mcprest.UnknownKey()
	}
	marker := a.marker(ctx, hash)
	if marker == revoked {
		return Identity{}, mcprest.UnknownKey()
	}
	if unknown || marker == unknownMarker {
		return Identity{}, mcprest.AuthUnavailable()
	}
	uid, app := userID(doc["user_id"]), docApp(doc)
	if uid == "" || id == "" || app == "" {
		return Identity{}, mcprest.UnknownKey()
	}
	return identity(uid, app, id, hash, effectiveScopes(doc), true, fill), nil
}

func unauthenticated(detail string) *apix.Error {
	return &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: detail}
}

func identity(uid, app, id, hash string, scopes []string, fresh, fill bool) Identity {
	return Identity{
		Principal: apix.Principal{Class: apix.AuthMCPKey, Tenant: uid, Scopes: scopes, RateKey: "mcp:" + uid + ":" + app + ":" + id},
		Key:       mcprest.KeyRef{ID: id, App: app, Hash: hash, Fresh: fresh, Fill: fill},
	}
}

func userID(value any) string {
	if s, ok := value.(string); ok && s == rules.Strip(s) && !rawKeyText.MatchString(s) {
		return s
	}
	return ""
}

func appID(value any) string {
	if s, ok := value.(string); ok && appShape.MatchString(s) && !rawKeyText.MatchString(s) {
		return s
	}
	return ""
}

func docApp(doc map[string]any) string {
	value, present := doc["app_id"]
	if !present {
		return defaultApp
	}
	return appID(value)
}

// GrantApp resolves the stored key's grant namespace for revocation.
func GrantApp(raw any) string {
	if id := appID(raw); id != "" {
		return id
	}
	return defaultApp
}
