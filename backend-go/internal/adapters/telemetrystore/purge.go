package telemetrystore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type attemptOwner struct {
	errFn func() error
	uid   string
}

func (a attemptOwner) Err() error     { return a.errFn() }
func (a attemptOwner) Tenant() string { return a.uid }

// Attempt records are owner-scoped. Recheck both ownership and expiry inside
// the deletion fence, including when Firestore retries the transaction.
func (s *Store) purgeAttempts(ctx context.Context, now time.Time) (int, error) {
	rows, err := s.expiryCandidates(ctx, attemptCollection, now)
	if err != nil {
		return 0, err
	}
	count := 0
	for _, row := range rows {
		owner, ok := row.Fields["owner"].(string)
		if !ok || !docstore.StorableID(owner) || !rules.Expired(row.Fields["expires_at"], now) {
			continue
		}
		ref, err := docstore.Doc(attemptCollection, lastSegment(row.Path))
		if err != nil {
			return 0, err
		}
		deleted := false
		err = s.fenced(ctx, attemptOwner{errFn: ctx.Err, uid: owner}, owner, func(tx *docstore.Tx) error {
			var fields map[string]any
			found, getErr := tx.Get(ref, &fields)
			deleted = getErr == nil && found && fields["owner"] == owner && rules.Expired(fields["expires_at"], now)
			if !deleted {
				return getErr
			}
			return tx.Delete(ref)
		})
		if errors.Is(err, docstore.ErrOwnerDeleting) {
			continue
		}
		if err != nil {
			return 0, err
		}
		if deleted {
			count++
		}
	}
	return count, nil
}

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
