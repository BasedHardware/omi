package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

const externalStagingSQL = `SELECT p.uid,p.content_id,p.epoch,p.chunk_key FROM session_external_parts p
		JOIN session_external_receipts r USING(uid,content_id,epoch)
		WHERE r.cancelled OR p.created_at<=statement_timestamp()-interval '7 days'
		OR EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=p.uid AND e.sealed_through>=p.epoch)
		OR EXISTS (SELECT FROM session_owner_privacy o WHERE o.uid=p.uid AND o.purge_staging)
		ORDER BY p.created_at,p.uid,p.content_id,p.chunk_key LIMIT 1`

func purgeExternalStaging(ctx context.Context, tx pgx.Tx, remove func(context.Context, string, string) error) (bool, error) {
	var uid, content, chunk string
	var epoch int64
	err := tx.QueryRow(ctx, externalStagingSQL).Scan(&uid, &content, &epoch, &chunk)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	var locked bool
	if lockErr := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock("+ownerLockKey+")", uid).Scan(&locked); lockErr != nil || !locked {
		return false, lockErr
	}
	var owned bool
	err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=$2)
		OR EXISTS (SELECT FROM session_external_parts WHERE uid=$1 AND chunk_key=$2 AND (content_id,epoch)<>($3,$4))`,
		uid, chunk, content, epoch).Scan(&owned)
	if err != nil {
		return false, err
	}
	if !owned {
		if removeErr := remove(ctx, uid, chunk); removeErr != nil {
			return false, removeErr
		}
	}
	if _, deleteErr := tx.Exec(ctx, `DELETE FROM session_external_parts
		WHERE uid=$1 AND content_id=$2 AND epoch=$3 AND chunk_key=$4`, uid, content, epoch, chunk); deleteErr != nil {
		return false, deleteErr
	}
	_, err = tx.Exec(ctx, `DELETE FROM session_external_receipts r WHERE uid=$1 AND content_id=$2 AND epoch=$3
		AND NOT committed AND NOT EXISTS (SELECT FROM session_external_parts p
			WHERE p.uid=r.uid AND p.content_id=r.content_id AND p.epoch=r.epoch)`, uid, content, epoch)
	return true, err
}
