package mcpoauthstore

import (
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
)

// Identity is a verified MCP credential. Key and App identify the persisted
// product grant, which must also authorize the specific memory operation.
type Identity struct {
	UID, App, Key string
	Scopes        []string
}

func keyScopes(d Doc) []string {
	defaults := rules.DefaultScopes()
	if d["explicit_scopes"] == true {
		values := list(d["scopes"])
		defaults = slices.DeleteFunc(defaults, func(s string) bool { return !slices.Contains(values, s) })
	}
	for _, scope := range rules.OptInScopes() {
		if slices.Contains(list(d["scopes"]), scope) {
			defaults = append(defaults, scope)
		}
	}
	slices.Sort(defaults)
	if d["explicit_scopes"] == true && validScopes(d["scopes"]) {
		created, _ := d["created_at"].(time.Time)
		return rules.UpgradeLegacyReadScopes(defaults, created)
	}
	return defaults
}

// Identify uses authoritative storage on every call. No positive Redis
// entry can outlive a deletion or substitute for a missing Firestore grant.
func (s Store) Identify(token, audience string) (Identity, error) {
	if raw, key := strings.CutPrefix(token, "omi_mcp_"); key {
		if len(raw) != 32 || raw != strings.ToLower(raw) {
			return Identity{}, nil
		}
		if strings.Trim(raw, "0123456789abcdef") != "" {
			return Identity{}, nil
		}
		return s.IdentifyKeyHash(digest(raw))
	}
	if !strings.HasPrefix(token, "omi_oat_") || audience == "" {
		return Identity{}, nil
	}
	docs, err := s.List("mcp_oauth_access_tokens", "__name__", digest(token))
	if err != nil || len(docs) != 1 {
		return Identity{}, err
	}
	d := docs[0]
	id, owner, app := text(d, "grant_id"), text(d, "uid"), text(d, "client_id")
	if !valid(id) || strings.TrimSpace(id) == "" || !valid(owner) || strings.TrimSpace(owner) == "" || strings.TrimSpace(app) == "" || !active(d, s.Now) || resource(text(d, "resource")) != resource(audience) {
		return Identity{}, nil
	}
	rows, err := s.List("mcp_oauth_grants", "__name__", id)
	if err != nil || len(rows) != 1 {
		return Identity{}, err
	}
	grant := rows[0]
	if !matches(grant, d, s.Now) {
		return Identity{}, nil
	}
	_, blocked, err := s.Get("mcp:oauth:revoked:" + digest(id))
	if err != nil || blocked {
		return Identity{}, err
	}
	return Identity{owner, app, id, list(d["scopes"])}, nil
}
func active(d Doc, now time.Time) bool {
	expiry, ok := d["expires_at"].(time.Time)
	_, present := d["revoked_at"]
	return ok && expiry.After(now) && present && !revoked(d)
}
func validScopes(v any) bool {
	scopes := list(v)
	if raw, ok := v.([]any); ok && len(raw) != len(scopes) {
		return false
	}
	for i, scope := range scopes {
		if !slices.Contains(rules.SupportedScopes(), scope) || slices.Contains(scopes[:i], scope) {
			return false
		}
	}
	return len(scopes) > 0
}
func matches(g, d Doc, now time.Time) bool {
	if !validScopes(g["scopes"]) || !validScopes(d["scopes"]) {
		return false
	}
	_, present := g["revoked_at"]
	if !present || revoked(g) || g["status"] != "active" || g["expires_at"] != nil && !active(g, now) {
		return false
	}
	if g["id"] != d["grant_id"] || g["uid"] != d["uid"] || g["client_id"] != d["client_id"] || g["resource"] != d["resource"] {
		return false
	}
	scopes := list(d["scopes"])
	for _, scope := range scopes {
		if !slices.Contains(list(g["scopes"]), scope) {
			return false
		}
	}
	return len(scopes) > 0
}

var appIDPattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$`)
var rawSecret = regexp.MustCompile(`omi_(mcp|dev)_[0-9a-f]{32}`)

// IdentifyKeyHash rechecks the original credential after a wait without retaining the bearer.
func (s Store) IdentifyKeyHash(hash string) (Identity, error) {
	rows, err := s.List("mcp_api_keys", "hashed_key", hash)
	if err != nil || len(rows) != 1 {
		return Identity{}, err
	}
	d := rows[0]
	uid, id, app := text(d, "user_id"), text(d, "id"), text(d, "app_id")
	if _, ok := d["app_id"]; !ok {
		app = "mcp-api"
	}
	if revoked(d) || !valid(uid) || strings.TrimSpace(uid) != uid || rawSecret.MatchString(uid) || !valid(id) || !appIDPattern.MatchString(app) || rawSecret.MatchString(app) || d["hashed_key"] != hash {
		return Identity{}, nil
	}
	_, blocked, err := s.Get("api_key:revoked:mcp:" + hash)
	if err != nil || blocked {
		return Identity{}, err
	}
	return Identity{uid, app, id, keyScopes(d)}, nil
}

func (s Store) memoryDecision(tx Tx, who Identity, write bool) (bool, error) {
	scope, flag := "memories.read", "default_read"
	if write {
		scope, flag = "memories.write", "write"
	}
	if who.UID != s.UID || !slices.Contains(who.Scopes, scope) {
		return false, nil
	}
	state, e := tx.Get("users/" + s.UID + "/memory_control/app_key_memory_grants")
	if e != nil {
		return false, e
	}
	entry := grantEntry(state, who.App, who.Key)
	return entry["enabled"] == true && entry[flag] == true && slices.Contains(list(entry["scopes"]), scope), nil
}
func grantEntry(state Doc, app, key string) Doc {
	for _, k := range []string{"grants", "mcp", "apps", app, "keys", key} {
		state = valueOrZero[Doc](state[k])
	}
	return state
}

// MemoryAccess resolves the authenticated credential ID under the caller's
// owner fence. Both the current credential and product grant must permit use.
func (s Store) MemoryAccess(credentialID string, oauth, write bool) (bool, error) {
	if !valid(credentialID) {
		return false, nil
	}
	path, owner, app := "mcp_api_keys/", "user_id", "app_id"
	if oauth {
		path, owner, app = grants, "uid", "client_id"
	}
	allowed := false
	err := s.run(func(tx Tx) error {
		allowed = false
		d, e := tx.Get(path + credentialID)
		if e != nil || d[owner] != s.UID || d["id"] != credentialID || revoked(d) {
			return e
		}
		client := text(d, app)
		scopes := list(d["scopes"])
		if !oauth {
			scopes = keyScopes(d)
			if client == "" {
				client = "mcp-api"
			}
		}
		allowed, e = s.memoryDecision(tx, Identity{s.UID, client, credentialID, scopes}, write)
		return e
	})
	return allowed, err
}

// AllowsMemoryRead checks the owner-scoped grant for an already verified MCP
// credential. API keys and OAuth grants use the same per-app document.
func AllowsMemoryRead(state Doc, who Identity) bool {
	entry := grantEntry(state, who.App, who.Key)
	scopes := list(entry["scopes"])
	if raw, ok := entry["scopes"].([]any); ok && len(raw) != len(scopes) {
		return false
	}
	return who.UID != "" && who.App != "" && who.Key != "" && slices.Contains(who.Scopes, "memories.read") &&
		entry["enabled"] == true && entry["default_read"] == true && !slices.Contains(scopes, "") && slices.Contains(scopes, "memories.read")
}
