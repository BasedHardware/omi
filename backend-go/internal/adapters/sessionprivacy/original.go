package sessionprivacy

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// DiscardUncommitted runs after releasing the upload's shared privacy lock.
// A concurrent upload may reuse a generation. Exclude it and check for SQL
// ownership before deleting anything, including after ambiguous commits.
// An unavailable database leaves cleanup to the staging lifecycle.
func (s Store) DiscardUncommitted(ctx context.Context, uid, content string, keys []session.IdempotencyKey, remove func(session.IdempotencyKey) error) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", uid); err != nil {
			return err
		}
		for _, key := range keys {
			var owned bool
			err := tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_external_receipts WHERE uid=$1 AND content_id=$2 AND committed)
				OR EXISTS(SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=$3)
				OR EXISTS(SELECT FROM session_external_parts WHERE uid=$1 AND chunk_key=$3)`, uid, content, key).Scan(&owned)
			if err != nil {
				return err
			}
			if !owned {
				if err = remove(key); err != nil {
					return err
				}
			}
		}
		return nil
	})
}

// A verified conversation purge also owns every original that contributed
// to its chunks. Keep the SQL receipt until all exact prefixes are gone.
func purgeOriginals(ctx context.Context, tx pgx.Tx, uid, key string, remove func(context.Context, string, string) error) error {
	rows, err := tx.Query(ctx, `SELECT content_id,epoch FROM session_external_receipts WHERE uid=$1 AND $2=ANY(keys) AND committed`, uid, key)
	if err != nil {
		return err
	}
	keys, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (string, error) {
		var id string
		var epoch int64
		scanErr := row.Scan(&id, &epoch)
		return string(session.OriginalKey(id, epoch)), scanErr
	})
	if err != nil {
		return err
	}
	for _, original := range keys {
		if err = remove(ctx, uid, original); err != nil {
			return err
		}
	}
	return nil
}

// DiscardRetry checks ownership by generation. The old receipt and failed
// chunk already exist, even if this particular upload never committed.
func (s Store) DiscardRetry(ctx context.Context, uid string, created map[session.IdempotencyKey]session.ObjectRef, remove func(session.IdempotencyKey) error) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", uid); err != nil {
			return err
		}
		for k, ref := range created {
			var used bool
			if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=$2 AND object_generation=$3)
 OR EXISTS (SELECT FROM session_external_parts WHERE uid=$1 AND chunk_key=$2)`, uid, k, ref.Generation).Scan(&used); err != nil {
				return err
			}
			if !used {
				if err := remove(k); err != nil {
					return err
				}
			}
		}
		return nil
	})
}

// onlyCovers is true for a receipt that names the purged piece without having brought it, and still has a
// piece of its own (SCA-10803). An upload is the first in upload_ids of the pieces it brought. Cancelling
// the receipt would refuse the phone's retry of audio that the deleted conversation never held.
const onlyCovers = `part.upload_ids[1]<>r.handle AND EXISTS (SELECT FROM session_chunks own WHERE own.uid=r.uid
 AND own.chunk_key=ANY(r.keys) AND own.chunk_key<>$2 AND own.upload_ids[1]=r.handle)`
