package devtailstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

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

// Revoke confirms the Redis denial before removing the key and its grant.
func (s *Store) Revoke(ctx context.Context, c apix.Call, mcp bool, id string) error {
	kind, consumer, defaultApp := family(mcp)
	key, err := docstore.Doc(kind+"_api_keys", id)
	if err != nil {
		return err
	}
	ref, err := grantRef(c.Tenant())
	if err != nil {
		return err
	}
	owner := c.Tenant()
	return s.Docs.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		var data, grants doc
		found, e := tx.Get(key, &data)
		if e != nil || !found || data["user_id"] != owner {
			return e
		}
		if _, e = tx.Get(ref, &grants); e != nil {
			return e
		}
		hash, ok := data["hashed_key"].(string)
		if !ok {
			return devtail.Refuse(503, "API key revocation temporarily unavailable")
		}
		if e = s.deny(ctx, kind, hash); e != nil {
			return e
		}
		if e = tx.Delete(key); e != nil || grants == nil {
			return e
		}
		app := defaultApp
		if mcp {
			app = s.MCPApp(data["app_id"])
			grants["updated_at"] = s.Clock.Now().UTC()
		}
		keys := nested(grants, "grants", consumer, "apps", app, "keys")
		delete(keys, id)
		return tx.Set(ref, grants)
	})
}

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
