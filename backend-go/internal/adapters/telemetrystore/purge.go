package telemetrystore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) purgeCollection(ctx context.Context, collection string, now time.Time) (int, error) {
	rows, scanErr := s.expiryCandidates(ctx, collection, now)
	if scanErr != nil || len(rows) == 0 {
		return 0, scanErr
	}
	deleted := 0
	err := s.globalWrite(ctx, func(tx *docstore.GlobalTx) error {
		deleted = 0
		var expired []docstore.Ref
		for _, row := range rows {
			ref, err := docstore.Doc(collection, lastSegment(row.Path))
			if err != nil {
				return err
			}
			var fields map[string]any
			found, err := tx.Get(ref, &fields)
			if err != nil {
				return err
			}
			if found && rules.Expired(fields["expires_at"], now) {
				expired = append(expired, ref)
			}
		}
		for _, ref := range expired {
			if err := tx.Delete(ref); err != nil {
				return err
			}
		}
		deleted = len(expired)
		return nil
	})
	if err != nil {
		return 0, err
	}
	return deleted, nil
}
