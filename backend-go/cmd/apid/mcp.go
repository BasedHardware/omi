package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/inboxwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpoauthstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	gate "github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const mcpBudget = 5 * time.Second

type mcpScopeKey struct{}

// Only a digest survives the wait. The first admission shares one deadline
// across the credential, Redis revocation marker and uncached deletion read.
type mcpAdmission struct {
	identity mcpoauthstore.Identity
	started  time.Time
	keyHash  string
	wait     bool
	oauth    *apix.Principal
}

func mcpScope(next func(context.Context, string, string) (context.Context, func(int))) func(context.Context, string, string) (context.Context, func(int)) {
	return func(ctx context.Context, method, pattern string) (context.Context, func(int)) {
		ctx, done := next(ctx, method, pattern)
		if strings.HasPrefix(pattern, "/v1/mcp/voice-inbox") {
			ctx = inboxwire.Scope(ctx)
		}
		if pattern == "/v1/mcp" || pattern == "/v1/mcp/sse" || pattern == mcpoauth.WaitPath {
			ctx = context.WithValue(ctx, mcpScopeKey{}, &mcpAdmission{started: time.Now(), wait: pattern == mcpoauth.WaitPath})
		}
		return ctx, done
	}
}

type mcpAuth struct {
	lookup           func(context.Context, string, string, string) ([]map[string]any, error)
	get              func(context.Context, string) (string, bool, error)
	issuer, resource string
}

func (b *batch) configureMCPAuth(auth apix.Authenticators, names []string) {
	if slices.Contains(names, "mcp-hosted") {
		verifier := b.mcpVerifier()
		auth[apix.AuthMCPKey], auth[apix.AuthMCPOAuth] = verifier, verifier
	}
	if slices.Contains(names, "agent-inbox") {
		auth[apix.AuthMCPKey] = inboxwire.Auth{Docs: b.docs, Redis: b.redis, Clock: clock.System{}, Other: auth[apix.AuthMCPKey]}
	}
}

func (b *batch) mcpVerifier() mcpAuth {
	issuer, resource := os.Getenv("MCP_AUTHORIZATION_SERVER_URL"), os.Getenv("MCP_RESOURCE_URL")
	if issuer == "" {
		issuer = "https://api.omi.me"
	}
	if resource == "" {
		resource = "https://api.omi.me/v1/mcp"
	}
	return mcpAuth{b.docs.LookupMCPCredential, b.redis.Get, issuer, resource}
}

func (a mcpAuth) store(ctx context.Context) mcpoauthstore.Store {
	return mcpoauthstore.Store{Now: time.Now(),
		List: func(root, field, value string) ([]map[string]any, error) { return a.lookup(ctx, root, field, value) },
		Get:  func(key string) (string, bool, error) { return a.get(ctx, key) },
	}
}

func (a mcpAuth) refused(in apix.Input) *apix.Error {
	if in.URLPath == mcpoauth.WaitPath {
		if !strings.HasPrefix(in.Header("Authorization"), "Bearer ") {
			return &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Missing or invalid Authorization header. Must be 'Bearer API_KEY'"}
		}
		key, ok := strings.CutPrefix(in.Header("Authorization"), "Bearer omi_mcp_")
		if !ok || len(key) != 32 || strings.Trim(key, "0123456789abcdef") != "" {
			return &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Malformed MCP API key. Expected omi_mcp_ followed by 32 hexadecimal characters; copy the full secret, not the displayed key prefix."}
		}
		return mcprest.UnknownKey()
	}
	path := "/v1/mcp"
	if in.URLPath == "/v1/mcp/sse" {
		path += "/sse"
	}
	scopes := rules.ReadOnlyScopes()
	slices.Sort(scopes)
	challenge := fmt.Sprintf(`Bearer resource_metadata="%s/.well-known/oauth-protected-resource%s", error="invalid_token", error_description="Valid Omi MCP OAuth bearer token required", scope="%s"`, a.issuer, path, strings.Join(scopes, " "))
	detail := "Missing, malformed, unknown, or revoked MCP credential. Use an omi_mcp_ key or MCP OAuth bearer token in Authorization; omi_dev_ keys belong to /v1/dev/."
	if in.Method == http.MethodDelete {
		detail = "Invalid or missing API key"
	}
	return &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: detail, Header: map[string]string{"WWW-Authenticate": challenge}}
}

func mcpRateKey(id mcpoauthstore.Identity) string {
	return "mcp:" + id.UID + ":" + id.App + ":" + id.Key
}

func (a mcpAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	var zero apix.Principal
	state, ok := ctx.Value(mcpScopeKey{}).(*mcpAdmission)
	if !ok {
		return zero, mcprest.AuthUnavailable()
	}
	// apix tries key first and returns the first refusal if neither accepts.
	// Resolve once, preserving 503 on an OAuth authority outage.
	if class == apix.AuthMCPOAuth {
		if state.oauth == nil {
			return zero, a.refused(in)
		}
		return *state.oauth, nil
	}
	if len(in.HeaderValues("Authorization")) != 1 {
		return zero, a.refused(in)
	}
	token, bearer := strings.CutPrefix(in.Header("Authorization"), "Bearer ")
	raw, key := strings.CutPrefix(token, "omi_mcp_")
	if state.wait && (!bearer || !key) {
		return zero, a.refused(in)
	}
	check, cancel := context.WithDeadline(ctx, state.started.Add(mcpBudget))
	defer cancel()
	id, err := a.store(check).Identify(token, a.resource)
	if err != nil || check.Err() != nil {
		return zero, mcprest.AuthUnavailable()
	}
	if id.UID == "" {
		return zero, a.refused(in)
	}
	state.identity = id
	p := apix.Principal{Tenant: id.UID, RateKey: mcpRateKey(id), Scopes: id.Scopes}
	if !key {
		state.oauth = &p
		return zero, a.refused(in)
	}
	if state.wait {
		if !slices.Contains(id.Scopes, "chat.read") {
			return zero, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Insufficient permissions. Required scope: chat.read"}
		}
		sum := sha256.Sum256([]byte(raw))
		state.keyHash = hex.EncodeToString(sum[:])
	}
	return p, nil
}

func (b *batch) mcpHosted() (apix.Unit, error) {
	if b.docs == nil || b.redis == nil || b.voiceRedis == nil {
		return apix.Unit{}, errors.New("MCP requires Firestore, Redis and a dedicated wait pool")
	}
	auth := b.mcpVerifier()
	product, err := b.mcpProduct()
	if err != nil {
		return apix.Unit{}, err
	}
	return mcpoauth.HostedReads(&voiceWait{batch: b, auth: auth, active: make(map[string]bool)}, product, auth.issuer, b.mode == ModeRoutes), nil
}

func (v *voiceWait) Recheck(ctx context.Context, c apix.Call) *apix.Error {
	state, ok := ctx.Value(mcpScopeKey{}).(*mcpAdmission)
	if !ok || state.keyHash == "" {
		return mcprest.AuthUnavailable()
	}
	check, cancel := context.WithTimeout(ctx, mcpBudget)
	defer cancel()
	id, err := v.auth.store(check).IdentifyKeyHash(state.keyHash)
	if err != nil {
		return mcprest.AuthUnavailable()
	}
	if id.UID == "" {
		return mcprest.UnknownKey()
	}
	if id.UID != c.Tenant() || mcpRateKey(id) != c.Principal().RateKey || !slices.Contains(id.Scopes, "chat.read") {
		return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Chat access is no longer available"}
	}
	fields, err := v.batch.docs.ReadDeletionMarker(check, id.UID)
	if err != nil || check.Err() != nil {
		return mcprest.AuthUnavailable()
	}
	if d := gate.Gate(fields != nil, fields["wipe_status"]); d.Blocked {
		return &apix.Error{Status: 403, Reason: apix.ReasonAccountDeleting, Detail: map[string]any{"code": d.Code, "status": d.Status, "retryable": false}}
	}
	return nil
}

// Read deletion state from the authority even when the shared negative cache
// has an entry. Redis activity hints match agent_reader.py and feature_activity.py
// and never grant access. Their failure must not turn into a credential denial.
func (b *batch) mcpGate(ctx context.Context, tenant string, state *mcpAdmission) (apix.Marker, error) {
	check, cancel := context.WithDeadline(ctx, state.started.Add(mcpBudget))
	defer cancel()
	fields, err := b.docs.ReadDeletionMarker(check, tenant)
	marker := apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}
	if err != nil || check.Err() != nil || gate.Gate(marker.Exists, marker.Status).Blocked {
		return marker, errors.Join(err, check.Err())
	}
	hint, stop := context.WithTimeout(check, 250*time.Millisecond)
	defer stop()
	if state.wait {
		const mark = `redis.call('SET',KEYS[1],'1','EX',1209600)
        redis.call('SET',KEYS[2],ARGV[1],'NX')
        return 1`
		_, err = b.redis.Do(hint, "EVAL", mark, "2", "users:"+tenant+":active:mcp", "feature_activity:markers_since", fmt.Sprint(time.Now().Unix()))
	} else {
		err = b.redis.SetEX(hint, "v3:agent_reader:"+tenant, "1", 30*24*time.Hour)
	}
	if err != nil {
		slog.WarnContext(ctx, "MCP activity mark unavailable")
	}
	return marker, nil
}
