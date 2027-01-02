package usercontentstore

import (
	"context"
	"encoding/base64"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// RedisRecapShareIndex implements the post-commit owner check used by recap deletes.
type RedisRecapShareIndex struct {
	Cache *redisx.Client
}

const removeOwnedShare = `
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
`

// RemoveIfOwner removes daily-summary:{id} only when it still points to owner.
func (r RedisRecapShareIndex) RemoveIfOwner(ctx context.Context, owner, summaryID string) error {
	if r.Cache == nil {
		return usercontent.ErrUnavailable
	}
	_, err := r.Cache.Do(ctx, "EVAL", removeOwnedShare, "1", "daily-summary:"+summaryID, owner)
	return err
}

// DeleteRecap fences existence and deletion together, then removes the owner's
// share entry. A stale share entry cannot expose a deleted recap.
func (s *SliceBStore) DeleteRecap(ctx context.Context, c apix.Call, id string) error {
	owner := c.Tenant()
	ref, err := child(owner, recaps, id)
	if err != nil {
		return err
	}
	err = s.fencedDelete(ctx, c, func(tx *docstore.Tx) error {
		row, readErr := get(tx, ref)
		if readErr != nil {
			return readErr
		}
		if len(row) == 0 || hiddenRecap(row) {
			return usercontent.ErrMissing
		}
		if s.cfg.ShareIndex == nil {
			return usercontent.ErrUnavailable
		}
		return tx.Delete(ref)
	})
	if err != nil {
		return err
	}
	return s.cfg.ShareIndex.RemoveIfOwner(ctx, owner, id)
}

// DeleteProfile removes only the profile field. Cache invalidation is best effort.
func (s *SliceBStore) DeleteProfile(ctx context.Context, c apix.Call) error {
	owner := c.Tenant()
	ref, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	err = s.fencedDelete(ctx, c, func(tx *docstore.Tx) error {
		if _, readErr := get(tx, ref); readErr != nil {
			return readErr
		}
		return tx.Update(ref, record{"ai_user_profile": docstore.DeleteField})
	})
	if err != nil {
		return err
	}
	s.store.invalidateProfile(ctx, owner, s.cfg.ProfileCache)
	return nil
}

func (s *Store) invalidateProfile(ctx context.Context, owner string, cfg ProfileCache) {
	if cfg.GlobalVersion == "" {
		cfg.GlobalVersion = "1"
	}
	if !cfg.Enabled {
		return
	}
	err := usercontent.ErrUnavailable
	if s.cache != nil {
		key := "fs:v" + cfg.GlobalVersion + ":user_ai_profile:v1:b64:" + base64.RawURLEncoding.EncodeToString([]byte(owner))
		_, err = s.cache.Del(ctx, key)
	}
	if err != nil && cfg.InvalidationError != nil {
		cfg.InvalidationError()
	}
}

func (s *SliceBStore) fencedDelete(ctx context.Context, c apix.Call, mutate func(*docstore.Tx) error) error {
	owner := c.Tenant()
	gate, err := docstore.Doc("legal_hold_deletion_gates", owner)
	if err != nil {
		return err
	}
	_, err = s.store.docs.FencedLimited(ctx, c, owner, 5, func(tx *docstore.Tx) error {
		var fields record
		exists, readErr := tx.Get(gate, &fields)
		if readErr != nil {
			return errors.Join(usercontent.ErrUnavailable, readErr)
		}
		if exists {
			if gateErr := CheckDestructiveGate(fields, owner, s.store.clock.Now()); gateErr != nil {
				return gateErr
			}
		}
		return mutate(tx)
	})
	if errors.Is(err, docstore.ErrMissing) {
		return usercontent.ErrMissing
	}
	if storeErr, ok := errors.AsType[*docstore.CallError](err); ok && storeErr.Code == "Aborted" {
		return usercontent.ErrAccountGateBusy
	}
	return err
}

// CheckDestructiveGate matches the owner destructive gate in database/legal_holds.py. These requests
// never acquire a gate. Treat undecodable authority as unavailable.
func CheckDestructiveGate(fields record, owner string, now time.Time) error {
	kind, kindOK := fields["kind"].(string)
	token, tokenOK := fields["token"].(string)
	started, startedOK := fields["started_at"].(time.Time)
	if fields["schema_version"] != "legal_hold_deletion_gate.v1" || fields["uid"] != owner ||
		!kindOK || strings.TrimSpace(kind) == "" || !tokenOK || strings.TrimSpace(token) == "" || !startedOK {
		return usercontent.ErrUnavailable
	}
	expires, expiryOK := fields["expires_at"].(time.Time)
	if fields["expires_at"] != nil && !expiryOK {
		return usercontent.ErrUnavailable
	}
	switch fields["state"] {
	case "failed", "completed":
		return nil
	case "running":
		if kind == "external_data_write" {
			return nil
		}
		remote, remoteOK := fields["remote_inflight"].(bool)
		if fields["remote_inflight"] != nil && !remoteOK {
			return usercontent.ErrUnavailable
		}
		if remote || ((!expiryOK || now.Before(expires)) && now.Sub(started) < 6*time.Hour) {
			return usercontent.ErrAccountGateBusy
		}
		return nil
	default:
		return usercontent.ErrUnavailable
	}
}

// A visibility edit uses the same source checks as an owner read.
func editableRecap(tx *docstore.Tx, owner string, ref docstore.Ref) error {
	row, readErr := get(tx, ref)
	if readErr != nil {
		return readErr
	}
	if len(row) == 0 || hiddenRecap(row) {
		return usercontent.ErrMissing
	}
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return err
	}
	ids := recapSources(row)
	refs := make([]docstore.Ref, len(ids))
	for i, id := range ids {
		if !docstore.StorableID(id) {
			return usercontent.ErrRecapSources
		}
		refs[i], err = child(owner, "deleted_conversations", id)
		if err != nil {
			return usercontent.ErrRecapSources
		}
	}
	return checkEditMarkers(tx, parent, refs)
}

// Match the owner read's empty-collection shortcut. A merge marker also
// hides a recap, even if the source document still exists.
func checkEditMarkers(tx *docstore.Tx, parent docstore.Ref, refs []docstore.Ref) error {
	if len(refs) >= 10 {
		probe, err := tx.ScanChildren(parent, docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1})
		if err != nil {
			return usercontent.ErrRecapSources
		}
		if len(probe) == 0 {
			return nil
		}
	}
	for group := range slices.Chunk(refs, 30) {
		markers, err := tx.ExistingChildren(parent, "deleted_conversations", group)
		if err != nil {
			return usercontent.ErrRecapSources
		}
		if len(markers) != 0 {
			return usercontent.ErrMissing
		}
	}
	return nil
}
