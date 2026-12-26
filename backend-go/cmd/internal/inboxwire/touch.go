package inboxwire

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"
	scopes "github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The scope fence precedes both rate accounting and apix.Call creation, so
// mcpkeys.Touch cannot run here. Refresh current keys only, never grant scopes.
func (r *request) touch(ctx context.Context) error {
	key, p := r.identity.Key, r.identity.Principal
	if !key.Fresh {
		return nil
	}
	var grants map[string]any
	err := r.docs.ReadTenant(ctx, liveOwner{ctx.Err, p.Tenant}, func(tx docstore.TenantReadTx) error {
		_, e := tx.Get([]string{"memory_control", "app_key_memory_grants"}, &grants)
		return e
	})
	if err != nil {
		return err
	}
	payload := ""
	err = r.Transaction(ctx, func(tx mcpkeys.KeyTx) error {
		payload = ""
		row, found, e := tx.Get(key.ID)
		if e != nil {
			return e
		}
		if !found || row["id"] != key.ID || row["user_id"] != p.Tenant || row["hashed_key"] != key.Hash || row["revoked_at"] != nil || row["status"] == "revoked" {
			return mcprest.ErrKeyRevoked
		}
		var created time.Time
		if ts, ok := row["created_at"].(time.Time); ok {
			created = ts
		}
		if !slices.Equal(p.Scopes, scopes.EffectiveKeyScopes(row["scopes"], row["explicit_scopes"] == true, created)) {
			return mcprest.ErrKeyRevoked
		}
		if row["app_id"] != key.App || row["last_used_at"] == nil || !freshGrant(grants, key, row) {
			return nil
		}
		if key.Fill {
			payload = r.cacheValue(row)
		}
		return tx.UpdateLastUsed(key.ID, r.clock.Now().UTC())
	})
	if err != nil {
		return err
	}
	return r.publishKey(ctx, payload)
}

func freshGrant(grants map[string]any, key mcprest.KeyRef, row map[string]any) bool {
	normalized := scopes.EffectiveKeyScopes(row["scopes"], row["explicit_scopes"] == true, time.Time{})
	if !sameScopes(row["scopes"], normalized) {
		return false
	}
	for _, field := range []string{"grants", "mcp", "apps", key.App, "keys", key.ID} {
		node, ok := grants[field].(map[string]any)
		if !ok && grants[field] != nil {
			return false
		}
		grants = node
	}
	read, write := slices.Contains(normalized, "memories.read"), slices.Contains(normalized, "memories.write")
	if !read && !write && len(grants) == 0 {
		return true
	}
	var want []string
	if read {
		want = append(want, "memories.read")
	}
	if write {
		want = append(want, "memories.write")
	}
	return grants["enabled"] == true && grants["archive_read"] == false && grants["default_read"] == read && grants["write"] == write && sameScopes(grants["scopes"], want)
}

func sameScopes(raw any, expected []string) bool {
	items, ok := raw.([]any)
	if !ok {
		return false
	}
	seen := map[string]bool{}
	for _, item := range items {
		name, valid := item.(string)
		if !valid || !slices.Contains(expected, name) {
			return false
		}
		seen[name] = true
	}
	return len(seen) == len(expected)
}

func (r *request) publishKey(ctx context.Context, payload string) error {
	hash := r.identity.Key.Hash
	marker := "api_key:revoked:mcp:" + hash
	if payload != "" {
		const fill = "if redis.call('EXISTS',KEYS[1])==1 then return 0 end redis.call('SET',KEYS[2],ARGV[1],'EX',3600) redis.call('SET',KEYS[3],ARGV[2],'EX',3600) return 1"
		if _, e := r.redis.Do(ctx, "EVAL", fill, "3", marker, "mcp_api_key_auth:"+hash, "mcp_api_key:"+hash, payload, r.identity.Principal.Tenant); e != nil && ctx.Err() != nil {
			return ctx.Err()
		}
	}
	if _, revoked, err := r.redis.Get(ctx, marker); err != nil {
		return err
	} else if revoked {
		return mcprest.ErrKeyRevoked
	}
	return nil
}

func (r *request) cacheValue(row map[string]any) string {
	p, key := r.identity.Principal, r.identity.Key
	vals := make([]string, len(p.Scopes))
	for i, scope := range p.Scopes {
		vals[i] = rules.ASCIIQuote(scope)
	}
	name, ok := row["name"].(string)
	if !ok {
		name = ""
	}
	return `{"user_id": ` + rules.ASCIIQuote(p.Tenant) + `, "scopes": [` + strings.Join(vals, ", ") + `], "key_id": ` + rules.ASCIIQuote(key.ID) + `, "app_id": ` + rules.ASCIIQuote(key.App) + `, "memory_grant_seeded": true, "auth_context_version": 4, "agent": ` + rules.ASCIIQuote(agentLabel(name)) + "}"
}

func agentLabel(name string) string {
	prefix, ok := strings.CutSuffix(strings.TrimSpace(name), " (Omi app)")
	if !ok {
		return "manual_key"
	}
	base := strings.ToLower(strings.TrimSpace(prefix))
	switch base {
	case "grok bot", "claude code":
		return strings.ReplaceAll(base, " ", "_")
	case "comet":
		return "perplexity"
	case "muse", "instinct", "hermes", "openclaw", "codex", "cursor", "chatgpt", "claude", "gemini", "perplexity", "manus", "copilot", "windsurf", "opencode", "goose", "cline":
		return base
	}
	return "custom"
}
