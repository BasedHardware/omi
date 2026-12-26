package taskintegrationsstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// SetDefault accepts an app key even when there is no connection yet.
func (s *Store) SetDefault(ctx context.Context, c apix.Call, key string) error {
	root, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		return tx.Merge(root, map[string]any{"default_task_integration": key})
	})
}

// SaveConnection keeps the original creation time on sparse updates.
func (s *Store) SaveConnection(ctx context.Context, c apix.Call, key string, fields taskintegrations.Document, now time.Time) error {
	return oauth.Save(ctx, s.docs, c, key, fields, now)
}

// DeleteConnection clears the selected default after removing its document.
func (s *Store) DeleteConnection(ctx context.Context, c apix.Call, key string) (bool, error) {
	removed, err := fenced(ctx, c, s.docs, func(o ownerTx) (bool, error) {
		ref, e := o.doc(integrations, key)
		if e != nil {
			return false, e
		}
		row, e := get(o.tx, ref)
		if e != nil || row == nil {
			return false, e
		}
		root, e := docstore.Doc("users", o.uid)
		if e != nil {
			return false, e
		}
		user, e := get(o.tx, root)
		if e != nil {
			return false, e
		}
		if e = o.tx.Delete(ref); e != nil {
			return false, e
		}
		if user["default_task_integration"] == key {
			return true, o.tx.Update(root, map[string]any{"default_task_integration": docstore.DeleteField})
		}
		return true, nil
	})
	if err != nil || !removed {
		return removed, err
	}
	current, err := s.Default(ctx, c)
	if err == nil && current.App != nil && string(*current.App) == key {
		err = s.SetDefault(ctx, c, "")
	}
	return true, err
}
