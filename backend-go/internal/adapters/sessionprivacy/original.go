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

// A missing key alone is not proof of erasure. Require both the per-receipt
// accounting and absence of any other surviving chunk for that owner.
const lastOriginalKeySQL = `(COALESCE(r.purged_count,0)+1=cardinality(r.keys)
 AND NOT EXISTS (SELECT FROM session_chunks live WHERE live.uid=r.uid AND live.chunk_key<>$2 AND live.chunk_key=ANY(r.keys)))`

// A verified conversation purge also owns every original that contributed
// to its chunks. Keep the SQL receipt until all exact prefixes are gone.
func purgeOriginals(ctx context.Context, tx pgx.Tx, uid, key string, remove func(context.Context, string, string) error) error {
	// Project only a boolean to the worker. An absent column on schema 008
	// cannot contain a pending obligation. Activation requires SourceReady.
	rows, err := tx.Query(ctx, `SELECT content_id,epoch,(to_jsonb(r)->>'v3_original_pending')::boolean IS TRUE
        FROM session_external_receipts r WHERE uid=$1 AND $2=ANY(keys) AND committed
        AND ((to_jsonb(r)->>'v3_original_pending')::boolean IS NOT TRUE OR `+lastOriginalKeySQL+`)`, uid, key)
	if err != nil {
		return err
	}
	var pending bool
	keys, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (string, error) {
		var id string
		var epoch int64
		var active bool
		scanErr := row.Scan(&id, &epoch, &active)
		pending = pending || active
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
	if pending {
		// SQL may reference the new column only once the matching row proves
		// it exists. Keep pending set until every original has been removed.
		_, err = tx.Exec(ctx, `UPDATE session_external_receipts r SET v3_original_pending=NULL
            WHERE uid=$1 AND $2=ANY(keys) AND committed AND v3_original_pending AND `+lastOriginalKeySQL, uid, key)
	}
	return err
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

// Save the debit in the same transaction that removes its only evidence.
// The session is already fenced, so use its last flushed revision here.
const savePurgeReceiptSQL = `WITH part AS (
 SELECT c.metadata,c.speech_seconds,c.upload_ids,
 c.state='silent' OR (c.state='complete' AND (c.result IS NULL OR
 (s.conversation_id IS NOT NULL AND c.backfill_revision IS DISTINCT FROM 0 AND s.flushed >= COALESCE(c.backfill_revision,s.revision)))) AS projected
 FROM session_chunks c LEFT JOIN sessions s USING(uid,session_id)
 WHERE c.uid=$1 AND c.chunk_key=$2)
 UPDATE session_external_receipts r SET cancelled=true,
 purged_count=COALESCE(purged_count,0)+1,
 purged_unprojected=COALESCE(purged_unprojected,false) OR NOT part.projected,
 purged_journal_seconds=COALESCE(purged_journal_seconds,0)+CASE WHEN part.projected AND r.handle=ANY(part.upload_ids)
 AND part.metadata->>'journal_content'=r.content_id THEN part.speech_seconds ELSE 0 END,
 purged_hold_seconds=COALESCE(purged_hold_seconds,0)+CASE WHEN part.projected AND r.handle=ANY(part.upload_ids)
 AND part.metadata->>'hold_content'=r.content_id THEN part.speech_seconds ELSE 0 END
 FROM part WHERE r.uid=$1 AND $2=ANY(r.keys)`
