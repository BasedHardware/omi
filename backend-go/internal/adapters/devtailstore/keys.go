package devtailstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strings"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) issue(ctx context.Context, c apix.Call, fields doc) (doc, error) {
	var b [16]byte
	rand.Read(b[:])
	secret := hex.EncodeToString(b[:])
	hash := sha256.Sum256([]byte(secret))
	id := uuid.NewString()
	key, err := docstore.Doc("dev_api_keys", id)
	if err != nil {
		return nil, err
	}
	scopes, ok := fields["scopes"].([]string)
	if !ok {
		return nil, devtail.Refuse(422, "Invalid scopes")
	}
	data := doc{"id": id,
		"user_id":      c.Tenant(),
		"app_id":       "developer_api",
		"hashed_key":   hex.EncodeToString(hash[:]),
		"name":         fields["name"],
		"key_prefix":   "omi_dev_" + secret[:4] + "..." + secret[28:],
		"created_at":   s.Clock.Now().UTC(),
		"last_used_at": nil,
		"scopes":       scopes}
	owner := c.Tenant()
	err = s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		if e := tx.Create(key, data); e != nil {
			return e
		}
		return seed(tx, owner, id, scopes)
	})
	if err != nil {
		return nil, err
	}
	out := project(data, "id name key_prefix created_at last_used_at scopes")
	out["key"] = "omi_dev_" + secret
	return out, nil
}

func grantRef(owner string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, "memory_control", "app_key_memory_grants")
}

func seed(tx *docstore.Tx, owner, id string, scopes []string) error {
	read, write := slices.Contains(scopes, "memories:read"), slices.Contains(scopes, "memories:write")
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
	return tx.Merge(ref, doc{"grants": doc{"developer_api": doc{"apps": doc{"developer_api": doc{"keys": doc{id: g}}}}}})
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

func (s *Store) revoke(ctx context.Context, c apix.Call, id string) (doc, error) {
	key, err := docstore.Doc("dev_api_keys", id)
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
		if e = s.deny(ctx, text(data["hashed_key"])); e != nil {
			return e
		}
		keys := grantKeys(grants)
		if _, exists := keys[id]; exists {
			delete(keys, id)
			if e = tx.Set(ref, grants); e != nil {
				return e
			}
		}
		return tx.Delete(key)
	})
	return doc{}, err
}

// Denial survives transaction retries and a failed cache purge.
func (s *Store) deny(ctx context.Context, hash string) error {
	unavailable := devtail.Refuse(503, "API key revocation temporarily unavailable")
	decoded, err := hex.DecodeString(hash)
	if err != nil || len(decoded) != sha256.Size || hash != strings.ToLower(hash) || s.Redis == nil {
		return unavailable
	}
	if e := ctx.Err(); e != nil {
		return e
	}
	v, err := s.Redis.Do(ctx, "SET", "api_key:revoked:dev:"+hash, "1")
	if err != nil || v.Str != "OK" {
		return unavailable
	}
	if _, err := s.Redis.Do(ctx, "DEL", "dev_api_key:"+hash); err != nil {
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
