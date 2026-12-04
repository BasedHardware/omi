package batchstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var _ batch.IngressPreparationReader = (*Store)(nil)

// PreparedIngress replays the original handle and the stored alias decisions
// without touching the packer, decoder, language probe or funding policy.
func (s *Store) PreparedIngress(ctx context.Context, a queue.Admitting, auth batch.Authority) (batch.IngressPreparation, bool, error) {
	if err := liveAdmission(a, auth.Owner); err != nil {
		return batch.IngressPreparation{}, false, err
	}
	var result batch.IngressPreparation
	err := s.ownerTx(ctx, auth.Owner, false, func(tx pgx.Tx) error {
		var state string
		err := tx.QueryRow(ctx, `SELECT upload_id,state FROM batch_uploads WHERE uid=$1 AND engine_epoch=$2 AND content_id=$3
            AND privacy_generation=$4`, auth.Owner.ID, auth.Owner.Epoch, auth.ContentID, auth.PrivacyGeneration).
			Scan(&auth.UploadID, &state)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		decision, err := replayPreparation(ctx, tx, auth.Owner, "", auth.PrivacyGeneration, auth.UploadID, state, true)
		if err != nil {
			return err
		}
		auth.ConversationIDs, err = preparedSubjects(ctx, tx, auth.Owner, auth.UploadID)
		if err != nil {
			return err
		}
		result.Authority, result.Decision = auth, decision
		if decision.Disposition != rules.CacheHit {
			result.Sources, err = preparedSources(ctx, tx, auth)
		}
		return err
	})
	return result, result.Decision.Digest != "", err
}

func preparedSources(ctx context.Context, tx pgx.Tx, auth batch.Authority) ([]batch.Authority, error) {
	rows, err := tx.Query(ctx, `SELECT c.upload_id,i.content_id,a.dependencies FROM batchreuse_source_aliases a
        JOIN batch_units u USING(uid,engine_epoch,unit_id)
        JOIN batch_units c ON c.uid=a.uid AND c.engine_epoch=a.engine_epoch AND c.unit_id=a.canonical_unit
        JOIN batch_uploads i ON i.uid=c.uid AND i.engine_epoch=c.engine_epoch AND i.upload_id=c.upload_id
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.upload_id=$3 ORDER BY u.ordinal`,
		auth.Owner.ID, auth.Owner.Epoch, auth.UploadID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (batch.Authority, error) {
		source := batch.Authority{Owner: auth.Owner, PrivacyGeneration: auth.PrivacyGeneration}
		err := row.Scan(&source.UploadID, &source.ContentID, &source.ConversationIDs)
		return source, err
	})
}
