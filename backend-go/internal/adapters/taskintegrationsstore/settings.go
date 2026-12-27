package taskintegrationsstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"fmt"
	"maps"
	"time"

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
	connects := key == "apple_reminders"
	if access := taskintegrations.String(fields, "access_token"); access != "" {
		connects = true
		var id [16]byte
		rand.Read(id[:])
		id[6] = id[6]&0x0f | 0x40
		id[8] = id[8]&0x3f | 0x80
		fields["connection_id"] = fmt.Sprintf("%x", id)
		refresh := taskintegrations.String(fields, "refresh_token")
		marks := []string{fmt.Sprintf("%x", sha256.Sum256([]byte(access))), ""}
		if refresh == "" {
			fields["refresh_token"] = docstore.DeleteField
		} else {
			marks[1] = fmt.Sprintf("%x", sha256.Sum256([]byte(refresh)))
		}
		fields["expires_at"] = docstore.DeleteField
		fields["credential_marks"] = marks
	}
	if !connects && fields["connected"] == true {
		delete(fields, "connected")
	}
	if _, ok := fields["connected"]; ok {
		fields["sign_in_refused"] = false
	}
	for k, v := range fields {
		if v == nil {
			fields[k] = docstore.DeleteField
		}
	}
	fields["updated_at"] = now
	saved, err := fenced(ctx, c, s.docs, func(o ownerTx) (bool, error) {
		ref, err := o.doc(integrations, key)
		if err != nil {
			return false, err
		}
		row, err := get(o.tx, ref)
		if err != nil {
			return false, err
		}
		if row != nil {
			return true, o.tx.Update(ref, fields)
		}
		if !connects {
			return false, nil
		}
		first := maps.Clone(fields)
		first["created_at"] = now
		return true, o.tx.Merge(ref, first)
	})
	if err == nil && !saved {
		return taskintegrations.ErrMissingConnection
	}
	return err
}

// DeleteConnection clears the selected default after removing its document.
func (s *Store) DeleteConnection(ctx context.Context, c apix.Call, key string) (bool, error) {
	return fenced(ctx, c, s.docs, func(o ownerTx) (bool, error) {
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
}
