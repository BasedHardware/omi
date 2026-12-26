// Package inboxwire connects the MCP key verifier to voice inbox requests.
package inboxwire

import (
	"context"
	"errors"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type scopeKey struct{}
type request struct {
	identity mcpkeys.Identity
	docs     *docstore.Store
	admitted bool
	redis    *redisx.Client
	clock    clock.Clock
}

// Scope keeps the verified document ID out of headers and the rate key parser.
func Scope(ctx context.Context) context.Context {
	return context.WithValue(ctx, scopeKey{}, new(request))
}

// Auth delegates unrelated MCP routes to their own authenticator.
type Auth struct {
	Docs  *docstore.Store
	Redis *redisx.Client
	Clock clock.Clock
	Other apix.Authenticator
}

// Authenticate selects the REST key verifier only inside an inbox request.
func (a Auth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	var zero apix.Principal
	r, ok := ctx.Value(scopeKey{}).(*request)
	if !ok {
		if a.Other != nil {
			return a.Other.Authenticate(ctx, class, in)
		}
		return zero, mcprest.AuthUnavailable()
	}
	if strings.HasPrefix(in.Header("Authorization"), "Bearer omi_oat_") {
		return zero, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "The voice inbox needs an MCP API key (omi_mcp_...), not an OAuth token. Ask the user for a key from the Omi app (Settings -> Connect an Agent)."}
	}
	if a.Docs == nil || a.Redis == nil || class != apix.AuthMCPKey {
		return zero, mcprest.AuthUnavailable()
	}
	r.docs, r.redis, r.clock = a.Docs, a.Redis, a.Clock
	verifier := mcpkeys.New(mcpkeys.Config{Docs: r, Redis: a.Redis, Clock: a.Clock})
	identity, err := verifier.Authenticate(ctx, in)
	if err != nil {
		return zero, err
	}
	r.identity = identity
	return identity.Principal, nil
}

func (r *request) FindByHash(ctx context.Context, hash string) (string, map[string]any, bool, error) {
	rows, err := r.docs.LookupMCPCredential(ctx, "mcp_api_keys", "hashed_key", hash)
	if err != nil || len(rows) != 1 {
		return "", nil, false, err
	}
	id, ok := rows[0]["id"].(string)
	if !ok || rows[0]["revoked_at"] != nil || rows[0]["status"] == "revoked" {
		return "", nil, false, nil
	}
	return id, rows[0], true, nil
}

type liveOwner struct {
	check func() error
	owner string
}

func (o liveOwner) Err() error     { return o.check() }
func (o liveOwner) Tenant() string { return o.owner }

func (r *request) Transaction(ctx context.Context, fn func(mcpkeys.KeyTx) error) error {
	uid := r.identity.Principal.Tenant
	if uid == "" {
		return mcprest.ErrAuthUnavailable
	}
	return r.docs.Fenced(ctx, liveOwner{ctx.Err, uid}, uid, func(tx *docstore.Tx) error {
		return fn(&keyTx{tx: tx, id: r.identity.Key.ID})
	})
}

type keyTx struct {
	tx     *docstore.Tx
	id     string
	scopes []string
}

func (t *keyTx) Get(id string) (map[string]any, bool, error) {
	if id != t.id {
		return nil, false, mcprest.ErrKeyRevoked
	}
	ref, err := docstore.Doc("mcp_api_keys", id)
	if err != nil {
		return nil, false, err
	}
	var row map[string]any
	found, err := t.tx.Get(ref, &row)
	if found && err == nil {
		t.scopes = storedScopes(row["scopes"])
	}
	return row, found, err
}

func (t *keyTx) UpdateLastUsed(id string, at time.Time) error {
	if id != t.id {
		return mcprest.ErrKeyRevoked
	}
	ref, err := docstore.Doc("mcp_api_keys", id)
	if err != nil {
		return err
	}
	fields := map[string]any{"last_used_at": at}
	if t.scopes != nil {
		fields["scopes"] = t.scopes
	}
	return t.tx.Update(ref, fields)
}

// Python sorts the stored set on refresh but preserves the old four-scope preset verbatim.
func storedScopes(raw any) []string {
	values, ok := raw.([]any)
	if !ok || len(values) < 2 {
		return nil
	}
	result := make([]string, len(values))
	for i, value := range values {
		scope, valid := value.(string)
		if !valid {
			return nil
		}
		result[i] = scope
	}
	slices.Sort(result)
	result = slices.Compact(result)
	if slices.Equal(result, []string{"action_items.read", "conversations.read", "goals.read", "memories.read"}) {
		return nil
	}
	return result
}

// Fence runs only for MCP inbox calls, after the account gate and before the shared read bucket.
type Fence struct{}

// Name identifies admission failures at mount.
func (Fence) Name() string { return "agent-inbox" }

// For excludes the public guide and the hosted MCP transport.
func (Fence) For(_, pattern string, policy apix.Policy) (apix.Admit, error) {
	var step apix.Admit
	if strings.HasPrefix(pattern, "/v1/mcp/voice-inbox") && slices.Contains(policy.Auth, apix.AuthMCPKey) {
		step = admit
	}
	return step, nil
}

func admit(ctx context.Context, p apix.Principal, _ apix.Input) (apix.Principal, *apix.Error) {
	r, ok := ctx.Value(scopeKey{}).(*request)
	if !ok || r.identity.Key.ID == "" || r.identity.Principal.Tenant != p.Tenant || p.Class != apix.AuthMCPKey {
		return p, mcprest.AuthUnavailable()
	}
	err := r.touch(ctx)
	if errors.Is(err, mcprest.ErrKeyRevoked) {
		return p, mcprest.UnknownKey()
	}
	if err != nil {
		return p, mcprest.AuthUnavailable()
	}
	const mark = "redis.call('SET',KEYS[1],'1','EX',1209600) redis.call('SET',KEYS[2],ARGV[1],'NX') return 1"
	if ctx.Err() != nil {
		return p, mcprest.AuthUnavailable()
	}
	if _, e := r.redis.Do(ctx, "EVAL", mark, "2", "users:"+p.Tenant+":active:mcp", "feature_activity:markers_since", strconv.FormatInt(r.clock.Now().Unix(), 10)); e != nil && ctx.Err() != nil {
		return p, mcprest.AuthUnavailable()
	}
	if !slices.Contains(p.Scopes, "chat.read") {
		return p, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Insufficient permissions. Required scope: chat.read"}
	}
	r.admitted = true
	return p, nil
}

// Key returns the verified document ID only after the fence admitted this caller.
func Key(ctx context.Context, c apix.Call) (string, error) {
	r, ok := ctx.Value(scopeKey{}).(*request)
	if !ok || !r.admitted || c.Tenant() != r.identity.Principal.Tenant || c.Principal().Class != apix.AuthMCPKey {
		return "", mcprest.AuthUnavailable()
	}
	return r.identity.Key.ID, nil
}
