package mcpkeys

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var errTouchConfig = errors.New("mcpkeys: touch dependencies missing")

// Touch checks fresh authority before recording last_used_at and attempting a cache fill.
func (a *Authenticator) Touch(ctx context.Context, call apix.Call, key mcprest.KeyRef) error {
	if !key.Fresh {
		return nil
	}
	if a.cfg.Docs == nil || a.cfg.Grants == nil || a.cfg.Clock == nil {
		return errTouchConfig
	}
	uid := call.Tenant()
	grant, err := a.cfg.Grants.MemoryGrants(ctx, call)
	if err != nil {
		return err
	}
	if callErr := call.Err(); callErr != nil {
		return callErr
	}
	fill, err := a.touchDoc(ctx, uid, key, grant)
	if err != nil {
		return err
	}
	if fill != "" && a.cfg.Redis != nil {
		// The fill is best effort; the independent marker read below decides admission.
		a.fillCache(ctx, key.Hash, fill, uid)
	}
	switch a.marker(ctx, key.Hash) {
	case revoked:
		return mcprest.ErrKeyRevoked
	case unknownMarker:
		return mcprest.ErrAuthUnavailable
	case active:
		return nil
	}
	return mcprest.ErrAuthUnavailable
}

func (a *Authenticator) touchDoc(ctx context.Context, uid string, key mcprest.KeyRef, grant map[string]any) (string, error) {
	var fill string
	now := a.cfg.Clock.Now().UTC()
	err := a.cfg.Docs.Transaction(ctx, func(tx KeyTx) error {
		fill = "" // The transaction may retry against a changed document.
		doc, exists, err := tx.Get(key.ID)
		if err != nil {
			return err
		}
		if !exists || doc["user_id"] != uid || doc["hashed_key"] != key.Hash {
			return mcprest.ErrKeyRevoked
		}
		app := appID(doc["app_id"])
		raw := doc["scopes"]
		scopes := normalizeScopes(raw, doc["explicit_scopes"] == true)
		if doc["id"] != key.ID || app == "" || scopeRepair(raw, scopes) ||
			!currentGrant(grant, app, key.ID, scopes) || doc["last_used_at"] == nil {
			return nil
		}
		if err := ctx.Err(); err != nil {
			return err
		}
		if err := tx.UpdateLastUsed(key.ID, now); err != nil {
			return err
		}
		if key.Fill {
			fill = cacheJSON(uid, key.ID, app, agentForName(doc["name"]), effectiveScopes(doc))
		}
		return nil
	})
	return fill, err
}
