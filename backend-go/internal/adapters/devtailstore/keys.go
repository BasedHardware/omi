package devtailstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) issue(ctx context.Context, c apix.Call, fields doc, mcp bool) (doc, error) {
	var b [16]byte
	rand.Read(b[:])
	secret := hex.EncodeToString(b[:])
	hash := sha256.Sum256([]byte(secret))
	id := uuid.NewString()
	kind, consumer, app := credential(mcp)
	key, err := docstore.Doc(kind+"_api_keys", id)
	if err != nil {
		return nil, err
	}
	scopes, ok := fields["scopes"].([]string)
	if !ok {
		return nil, devtail.Refuse(422, "Invalid scopes")
	}
	prefix := "omi_" + kind + "_"
	now := s.Clock.Now().UTC().Truncate(time.Microsecond)
	data := doc{"id": id,
		"user_id":      c.Tenant(),
		"app_id":       app,
		"hashed_key":   hex.EncodeToString(hash[:]),
		"name":         fields["name"],
		"key_prefix":   prefix + secret[:4] + "..." + secret[28:],
		"created_at":   now,
		"last_used_at": nil,
		"scopes":       scopes}
	if fields["explicit_scopes"] == true {
		data["explicit_scopes"] = true
	}
	if ttl, ok := fields["unclaimed_ttl_seconds"].(int64); ok {
		data["unclaimed_expires_at"] = now.Add(time.Duration(ttl) * time.Second)
	}
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		if e := tx.Create(key, data); e != nil {
			return e
		}
		return seed(tx, owner, id, consumer, app, scopes, now)
	})
	if err != nil {
		return nil, err
	}
	out := project(data, "id name key_prefix created_at last_used_at scopes")
	out["key"] = prefix + secret
	if now.Nanosecond() != 0 {
		out["created_at"] = now.Format("2006-01-02T15:04:05.000000Z")
	}
	if mcp {
		out["app_id"] = app
		out["voice_inbox"] = nil
	}
	return out, nil
}

func credential(mcp bool) (kind, consumer, app string) {
	if mcp {
		return "mcp", "mcp", "mcp-api"
	}
	return "dev", "developer_api", "developer_api"
}

func grantRef(owner string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "memory_control", "app_key_memory_grants")
}

func seed(tx *docstore.Tx, owner, id, consumer, app string, scopes []string, now time.Time) error {
	prefix := "memories:"
	if consumer == "mcp" {
		prefix = "memories."
	}
	read, write := slices.Contains(scopes, prefix+"read"), slices.Contains(scopes, prefix+"write")
	if !read && !write {
		return nil
	}
	ref, err := grantRef(owner)
	if err != nil {
		return err
	}
	var allowed []string
	if read {
		allowed = append(allowed, "memories.read")
	}
	if write {
		allowed = append(allowed, "memories.write")
	}
	g := doc{"enabled": true, "default_read": read, "write": write, "archive_read": false, "scopes": allowed}
	payload := doc{"grants": doc{consumer: doc{"apps": doc{app: doc{"keys": doc{id: g}}}}}}
	if consumer == "mcp" {
		payload["updated_at"] = now
	}
	return tx.Merge(ref, payload)
}

func nested(d doc, path ...string) doc {
	for _, k := range path {
		child, ok := d[k].(doc)
		if !ok {
			return nil
		}
		d = child
	}
	return d
}

func grantKeys(d doc) doc {
	return nested(d, "grants", "developer_api", "apps", "developer_api", "keys")
}

func authorize(tx *docstore.Tx, principal apix.Principal, write bool) error {
	id, ok := strings.CutPrefix(principal.RateKey, "dev:"+principal.Tenant+":developer_api:")
	denied := devtail.Refuse(403, "This credential is not permitted to access memories.")
	if !ok || id == "" {
		return denied
	}
	ref, err := grantRef(principal.Tenant)
	if err != nil {
		return err
	}
	var d doc
	if _, err := tx.Get(ref, &d); err != nil {
		return err
	}
	g := nested(grantKeys(d), id)
	flag, permission := "default_read", "memories.read"
	if write {
		flag, permission = "write", "memories.write"
	}
	scopes, valid := g["scopes"].([]any)
	if !valid || g["enabled"] != true || g[flag] != true || !validGrantScopes(scopes, permission) {
		return denied
	}
	return nil
}

func (s *Store) revoke(ctx context.Context, c apix.Call, id string, mcp bool) (doc, error) {
	kind, consumer, app := credential(mcp)
	key, err := docstore.Doc(kind+"_api_keys", id)
	if err != nil {
		return nil, err
	}
	ref, err := grantRef(c.Tenant())
	if err != nil {
		return nil, err
	}
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var data, grants doc
		found, e := tx.Get(key, &data)
		if e != nil || !found || data["user_id"] != owner {
			return e
		}
		if _, e = tx.Get(ref, &grants); e != nil {
			return e
		}
		if e = s.deny(ctx, kind, text(data["hashed_key"])); e != nil {
			return e
		}
		grantApp := grantApplication(mcp, app, text(data["app_id"]))
		keys := nested(grants, "grants", consumer, "apps", grantApp, "keys")
		if _, exists := keys[id]; exists || mcp && grants != nil {
			if mcp {
				grants["updated_at"] = s.Clock.Now().UTC()
			}
			delete(keys, id)
			if e = tx.Set(ref, grants); e != nil {
				return e
			}
		}
		return tx.Delete(key)
	})
	return doc{}, err
}

var appPattern = regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
var tokenPattern = regexp.MustCompile("omi_(mcp|dev)_[0-9a-f]{32}")

// Denial survives transaction retries and a failed cache purge.
func (s *Store) deny(ctx context.Context, kind, hash string) error {
	unavailable := devtail.Refuse(503, "API key revocation temporarily unavailable")
	decoded, err := hex.DecodeString(hash)
	if err != nil || len(decoded) != sha256.Size || hash != strings.ToLower(hash) || s.Redis == nil {
		return unavailable
	}
	if e := ctx.Err(); e != nil {
		return e
	}
	v, err := s.Redis.Do(ctx, "SET", "api_key:revoked:"+kind+":"+hash, "1")
	if err != nil || v.Str != "OK" {
		return unavailable
	}
	args := []string{"DEL", kind + "_api_key:" + hash}
	if kind == "mcp" {
		args = append(args, "mcp_api_key_auth:"+hash)
	}
	if _, err := s.Redis.Do(ctx, args...); err != nil {
		return unavailable
	}
	return nil
}

func validGrantScopes(scopes []any, permission string) bool {
	found := false
	for _, raw := range scopes {
		scope := text(raw)
		if scope == "" {
			return false
		}
		found = found || scope == permission
	}
	return found
}

func grantApplication(mcp bool, fallback, stored string) string {
	if mcp && appPattern.MatchString(stored) && !tokenPattern.MatchString(stored) {
		return stored
	}
	return fallback
}
