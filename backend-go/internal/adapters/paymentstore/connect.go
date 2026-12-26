package paymentstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// DefaultStripe preserves an existing preference across repeated deliveries.
func (s *Store) DefaultStripe(ctx context.Context, c apix.Call) error {
	ref, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return err
	}
	return s.docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var user map[string]any
		if _, err := tx.Get(ref, &user); err != nil {
			return err
		}
		if user["default_payment_method"] != nil {
			return nil
		}
		return tx.Update(ref, map[string]any{"default_payment_method": "stripe"})
	})
}
