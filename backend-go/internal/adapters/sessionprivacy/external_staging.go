package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

const externalStagingSQL = `SELECT p.uid,p.content_id,p.epoch,p.chunk_key FROM session_external_parts p
		JOIN session_external_receipts r USING(uid,content_id,epoch)
		WHERE (p.retry_at IS NULL OR p.retry_at<=statement_timestamp())
		AND (r.cancelled OR p.created_at<=statement_timestamp()-interval '7 days'
		OR EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=p.uid AND e.sealed_through>=p.epoch)
		OR EXISTS (SELECT FROM session_owner_privacy o WHERE o.uid=p.uid AND o.purge_staging))
		ORDER BY p.created_at,p.uid,p.content_id,p.chunk_key LIMIT 1 FOR UPDATE OF p SKIP LOCKED`

func waitPartSQL() string {
	return `UPDATE session_external_parts SET wait_reason=$1,retry_at=` + backoffSQL("created_at") + `
		WHERE uid=$2 AND content_id=$3 AND epoch=$4 AND chunk_key=$5`
}

func (s Store) purgeExternalStaging(ctx context.Context, e Eraser) (bool, error) {
	var uid, content, chunk string
	var epoch int64
	var found bool
	ctx, work := e.slice(ctx)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		err := tx.QueryRow(ctx, externalStagingSQL).Scan(&uid, &content, &epoch, &chunk)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		found = true
		return purgePart(ctx, tx, work, uid, content, epoch, chunk)
	})
	work.end(ctx, err)
	if err == nil || !found {
		return found, err
	}
	return s.settle(ctx, err, waitPartSQL(), uid, content, epoch, chunk)
}

func purgePart(ctx context.Context, tx pgx.Tx, work *slice, uid, content string, epoch int64, chunk string) error {
	locked, err := tryOwner(ctx, tx, uid)
	if err != nil {
		return err
	}
	if !locked {
		_, err = tx.Exec(ctx, `UPDATE session_external_parts SET retry_at=clock_timestamp()+interval '30 seconds'
			WHERE uid=$1 AND content_id=$2 AND epoch=$3 AND chunk_key=$4`, uid, content, epoch, chunk)
		return err
	}
	if err = work.permit(ctx, uid); err != nil {
		return err
	}
	var owned bool
	// A chunk whose audio was erased does not name a copy staged since.
	err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=$2 AND object_uri IS NOT NULL)
		OR EXISTS (SELECT FROM session_external_parts WHERE uid=$1 AND chunk_key=$2 AND (content_id,epoch)<>($3,$4))`,
		uid, chunk, content, epoch).Scan(&owned)
	if err != nil {
		return err
	}
	if !owned {
		if err = work.remove(ctx, uid, chunk); err != nil {
			return err
		}
	}
	if _, err = tx.Exec(ctx, `DELETE FROM session_external_parts
		WHERE uid=$1 AND content_id=$2 AND epoch=$3 AND chunk_key=$4`, uid, content, epoch, chunk); err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `DELETE FROM session_external_receipts r WHERE uid=$1 AND content_id=$2 AND epoch=$3
		AND NOT committed AND NOT EXISTS (SELECT FROM session_external_parts p
			WHERE p.uid=r.uid AND p.content_id=r.content_id AND p.epoch=r.epoch)`, uid, content, epoch)
	return err
}
