package mcpkeys

import (
	"context"
	"encoding/json"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
)

const fillIfActive = `
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
for i = 2, #KEYS do
    redis.call('SET', KEYS[i], ARGV[i], 'EX', ARGV[1])
end
return 1
`

type markerState uint8

const (
	unknownMarker markerState = iota
	active
	revoked
)

func markerKey(hash string) string  { return "api_key:revoked:mcp:" + hash }
func contextKey(hash string) string { return "mcp_api_key_auth:" + hash }
func legacyKey(hash string) string  { return "mcp_api_key:" + hash }

func (a *Authenticator) marker(ctx context.Context, hash string) markerState {
	if a.cfg.Redis == nil {
		return unknownMarker
	}
	value, err := a.cfg.Redis.Do(ctx, "GET", markerKey(hash))
	switch {
	case err != nil:
		return unknownMarker
	case value.Nil:
		return active
	case value.Str != "":
		return revoked
	default:
		return unknownMarker
	}
}

func (a *Authenticator) cached(ctx context.Context, hash string) (Identity, bool) {
	value, err := a.cfg.Redis.Do(ctx, "GET", contextKey(hash))
	if err != nil {
		return Identity{}, false
	}
	if value.Nil || value.Str == "" {
		legacy, err := a.cfg.Redis.Do(ctx, "GET", legacyKey(hash))
		return Identity{}, err == nil && utf8.ValidString(legacy.Str)
	}
	var doc map[string]any
	if !utf8.ValidString(value.Str) || json.Unmarshal([]byte(value.Str), &doc) != nil || doc == nil {
		return Identity{}, false
	}
	id, hasID := doc["key_id"].(string)
	uid, app := userID(doc["user_id"]), appID(doc["app_id"])
	scopes := normalizeScopes(doc["scopes"], true)
	if doc["auth_context_version"] != float64(3) || uid == "" || app == "" || !hasID || id == "" ||
		len(scopes) == 0 || scopeRepair(doc["scopes"], scopes) {
		return Identity{}, true
	}
	return identity(uid, app, id, hash, scopes, false, true), true
}

func cacheJSON(uid, id, app, agent string, scopes []string) string {
	list := make([]string, len(scopes))
	for i, scope := range scopes {
		list[i] = rules.ASCIIQuote(scope)
	}
	body := `{"user_id": ` + rules.ASCIIQuote(uid) + `, "scopes": [` + strings.Join(list, ", ") +
		`], "key_id": ` + rules.ASCIIQuote(id) + `, "app_id": ` + rules.ASCIIQuote(app) +
		`, "memory_grant_seeded": true, "auth_context_version": 3`
	if agent != "" {
		body += `, "agent": ` + rules.ASCIIQuote(agent)
	}
	return body + "}"
}

func agentForName(raw any) string {
	name, valid := raw.(string)
	if !valid {
		return "manual_key"
	}
	base, ok := strings.CutSuffix(strings.TrimSpace(name), " (Omi app)")
	if !ok {
		return "manual_key"
	}
	base = strings.ToLower(strings.TrimSpace(base))
	switch base {
	case "grok bot":
		return "grok_bot"
	case "claude code":
		return "claude_code"
	case "comet":
		return "perplexity"
	case "muse", "instinct", "hermes", "openclaw", "codex", "cursor", "chatgpt", "claude", "gemini",
		"perplexity", "manus", "copilot", "windsurf", "opencode", "goose", "cline":
		return base
	default:
		return "custom"
	}
}

func (a *Authenticator) fillCache(ctx context.Context, hash, payload, uid string) bool {
	reply, err := a.cfg.Redis.Do(ctx, "EVAL", fillIfActive, "3", markerKey(hash), contextKey(hash), legacyKey(hash), "3600", payload, uid)
	return err == nil && reply.Int == 1
}
