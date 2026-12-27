package integrationsstore

import (
	"context"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Save keeps the original creation time across concurrent device updates.
func (s *Store) Save(ctx context.Context, call apix.Call, key string, fields map[string]any, now time.Time) error {
	ref, err := docstore.Doc("users", call.Tenant(), "integrations", key)
	if err != nil {
		return internalReadError()
	}
	fields["updated_at"] = now.UTC().Truncate(time.Microsecond)
	updates := make(map[string]any)
	for k, v := range fields {
		if data, ok := v.(map[string]any); ok {
			mergeFields(updates, k, data)
		} else {
			updates[k] = v
		}
	}
	return s.transactRead(ctx, call, s.docs.Fenced, func(tx *docstore.Tx) error {
		return writeConnection(tx, ref, fields, updates)
	})
}

func writeConnection(tx *docstore.Tx, ref docstore.Ref, fields, updates map[string]any) error {
	found, err := tx.Get(ref, &struct{}{})
	if err != nil {
		return err
	}
	if found {
		return tx.Update(ref, updates)
	}
	created := maps.Clone(fields)
	created["created_at"] = fields["updated_at"]
	return tx.Create(ref, created)
}

// Python's merge=True replaces an empty map, while MergeAll omits its field path.
// These paths contain only the fixed health category and metric names.
func mergeFields(updates map[string]any, prefix string, fields map[string]any) {
	for key, value := range fields {
		path := prefix + "." + key
		if nested, ok := value.(map[string]any); ok && len(nested) > 0 {
			mergeFields(updates, path, nested)
		} else {
			updates[path] = value
		}
	}
}

// Disconnect reports whether a connection existed in the committing snapshot.
func (s *Store) Disconnect(ctx context.Context, call apix.Call, key string) (bool, error) {
	ref, err := docstore.Doc("users", call.Tenant(), "integrations", key)
	if err != nil {
		return false, internalReadError()
	}
	var found bool
	err = s.transactRead(ctx, call, s.docs.Fenced, func(tx *docstore.Tx) error {
		var readErr error
		found, readErr = tx.Get(ref, &struct{}{})
		if readErr != nil || !found {
			return readErr
		}
		return tx.Delete(ref)
	})
	return found, err
}
