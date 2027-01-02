package docstoretest

import (
	"context"

	"cloud.google.com/go/firestore"
)

// SetAll replaces every named document in one transaction, without the fence.
func SetAll(ctx context.Context, client *firestore.Client, docs map[string]map[string]any) error {
	return client.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
		for path, fields := range docs {
			if err := tx.Set(client.Doc(path), fields); err != nil {
				return err
			}
		}
		return nil
	})
}
