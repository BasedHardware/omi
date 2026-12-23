package sessionprivacy

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const enqueuePurge = `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,$2)
	ON CONFLICT (uid,conversation_id) DO NOTHING`

// EnqueueConversation records a conversation for deferred purge.
func (s Store) EnqueueConversation(ctx context.Context, uid, conversation string) error {
	if !ValidID(uid) || !ValidID(conversation) {
		return errors.New("invalid conversation purge identity")
	}
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", uid); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,$2)
			ON CONFLICT (uid,conversation_id) DO UPDATE SET inferred=false
			WHERE session_privacy_purges.inferred`, uid, conversation)
		return err
	})
}

// A purge excludes in-progress uploads for the same owner, including GCS
// staging before the SQL chunk exists. It does not lock any other owner.
const ownerLockKey = pg.SessionPrivacyLockKey

// Capture describes the capture interval and optional conversation target for admission.
type Capture = pg.SessionCapture

// Admit checks the owner and capture fences while serializing upload admission.
func (s Store) Admit(ctx context.Context, uid string, spans []Capture, gap float64, upload func() error) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+ownerLockKey+")", uid); err != nil {
			return err
		}
		blocked, err := pg.SessionCaptureBlocked(ctx, tx, uid, spans, gap)
		if err != nil {
			return err
		}
		if blocked {
			return queue.ErrErased
		}
		return upload()
	})
}

const purgeDueSQL = `SELECT uid,conversation_id,fenced_at IS NOT NULL,inferred FROM session_privacy_purges
			WHERE finished_at IS NULL AND retry_at<=statement_timestamp()
			ORDER BY retry_at,enqueued_at LIMIT 1 FOR UPDATE SKIP LOCKED`

// Purge processes a single durable obligation. The object remover accepts a
// blank chunk key for the session staging prefix of exactly one owner.
func (s Store) Purge(
	ctx context.Context,
	remove func(context.Context, string, string) error,
	verifyDeleted func(context.Context, string, string) (bool, error),
) (bool, error) {
	var processed bool
	var cleanupErr error
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		var uid, conversation string
		var fenced, inferred bool
		err := tx.QueryRow(ctx, purgeDueSQL).Scan(&uid, &conversation, &fenced, &inferred)
		if errors.Is(err, pgx.ErrNoRows) {
			processed, err = purgeRefusedStaging(ctx, tx, remove, &cleanupErr)
			if processed || err != nil {
				return err
			}
			processed, err = purgeExternalStaging(ctx, tx, remove)
			return err
		}
		if err != nil {
			return err
		}
		processed = true
		if inferred && !fenced {
			deleted, verifyErr := verifyDeleted(ctx, uid, conversation)
			if verifyErr != nil {
				cleanupErr = verifyErr
				return retryPurge(ctx, tx, uid, conversation)
			}
			if !deleted {
				_, err := tx.Exec(ctx, "DELETE FROM session_privacy_purges WHERE uid=$1 AND conversation_id=$2", uid, conversation)
				return err
			}
		}
		return s.runPurge(ctx, tx, uid, conversation, fenced, remove, &cleanupErr)
	})
	return processed, errors.Join(err, cleanupErr)
}

func purgeRefusedStaging(ctx context.Context, tx pgx.Tx, remove func(context.Context, string, string) error, cleanupErr *error) (bool, error) {
	var uid, key string
	err := tx.QueryRow(ctx, `SELECT uid,chunk_key FROM session_chunks
		WHERE staging_purge_at<=statement_timestamp()
		ORDER BY staging_purge_at LIMIT 1 FOR UPDATE SKIP LOCKED`).Scan(&uid, &key)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	// Lock ordering matches deletion cleanup. Try the owner lock to avoid a
	// deadlock with an owner notice that is already waiting for this row.
	var locked bool
	if lockErr := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock("+ownerLockKey+")", uid).Scan(&locked); lockErr != nil {
		return true, lockErr
	}
	if locked {
		*cleanupErr = purgeOriginals(ctx, tx, uid, key, remove)
		if *cleanupErr == nil {
			*cleanupErr = remove(ctx, uid, key)
		}
	}
	if !locked || *cleanupErr != nil {
		_, err = tx.Exec(ctx, `UPDATE session_chunks SET staging_purge_at=clock_timestamp()+interval '30 seconds'
			WHERE uid=$1 AND chunk_key=$2`, uid, key)
		return true, err
	}
	_, err = tx.Exec(ctx, `UPDATE session_chunks SET staging_purge_at=NULL,object_uri=NULL,object_generation=NULL
		WHERE uid=$1 AND chunk_key=$2`, uid, key)
	return true, err
}

func (s Store) runPurge(ctx context.Context, tx pgx.Tx, uid, conversation string, fenced bool, remove func(context.Context, string, string) error, cleanupErr *error) error {
	var locked bool
	if queryErr := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock("+ownerLockKey+")", uid).Scan(&locked); queryErr != nil {
		return queryErr
	}
	if !locked {
		return retryPurge(ctx, tx, uid, conversation)
	}
	if !fenced {
		return fencePurge(ctx, tx, uid, conversation)
	}
	done, err := purgeObjects(ctx, tx, uid, conversation, remove)
	if err != nil {
		*cleanupErr = err
		return retryPurge(ctx, tx, uid, conversation)
	}
	if !done {
		return nil
	}
	if conversation != "" {
		if err = s.discardProvisional(ctx, tx, uid, conversation); err != nil {
			*cleanupErr = err
			return retryPurge(ctx, tx, uid, conversation)
		}
	}
	return finishPurge(ctx, tx, uid, conversation)
}

// Initialize may have created a standalone document without acknowledging it
// in SQL. Several journal generations can name the same recording. Retain
// their fenced session rows until every cleanup has been acknowledged.
func (s Store) discardProvisional(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	// Device witnesses survive until the first acknowledged flush or an
	// empty discard. Both the session and the live target can be purged.
	rows, err := tx.Query(ctx, `SELECT session_id, target_conversation_id='' FROM sessions
		WHERE `+matchesPurge+` AND kind='external_upload'
		  AND initialize_started_at IS NOT NULL AND deleted_at IS NOT NULL
		  AND ((target_conversation_id=$2 AND session_id<>$2 AND conversation_id IS NULL)
		    OR (target_conversation_id='' AND flushed=0 AND (conversation_id IS NULL OR live)))
		ORDER BY session_id`, uid, conversation)
	if err != nil {
		return err
	}
	type cleanup struct {
		ID     string
		Device bool
	}
	items, err := pgx.CollectRows(rows, pgx.RowToStructByPos[cleanup])
	if err != nil {
		return err
	}
	for _, item := range items {
		if s.DiscardProvisional == nil {
			return errors.New("missing provisional session cleanup")
		}
		if err := s.DiscardProvisional(ctx, uid, item.ID, item.Device); err != nil {
			return err
		}
	}
	return nil
}

const matchesPurge = "uid=$1 AND ($2='' OR conversation_id=$2 OR (conversation_id IS NULL AND (session_id=$2 OR target_conversation_id=$2)))"

func fencePurge(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	if _, err := tx.Exec(ctx, "UPDATE sessions SET deleted_at=clock_timestamp() WHERE deleted_at IS NULL AND "+matchesPurge, uid, conversation); err != nil {
		return err
	}
	// Existing external workers may still be returning results. Allow their
	// already-issued leases time to settle before clearing their chunk prefix.
	_, err := tx.Exec(ctx, `UPDATE session_privacy_purges SET fenced_at=clock_timestamp(),
		retry_at=GREATEST(clock_timestamp(), COALESCE((
			SELECT LEAST(COALESCE(max(c.lease_until),clock_timestamp()),clock_timestamp()+interval '15 minutes')
			FROM session_chunks c JOIN sessions s USING (uid,session_id)
			WHERE s.`+matchesPurge+`),clock_timestamp())),
		capture_start_s=CASE WHEN $2<>'' THEN (SELECT min(capture_start_s) FROM sessions WHERE `+matchesPurge+`) END,
		capture_end_s=CASE WHEN $2<>'' THEN (SELECT max(capture_end_s) FROM sessions WHERE `+matchesPurge+`) END
		WHERE uid=$1 AND conversation_id=$2`, uid, conversation)
	if err != nil || conversation == "" {
		return err
	}
	_, err = tx.Exec(ctx, `UPDATE session_external_receipts r SET cancelled=true
		WHERE r.uid=$1 AND NOT r.committed AND EXISTS (
			SELECT FROM session_external_parts part JOIN session_privacy_purges p USING(uid)
			WHERE part.uid=r.uid AND part.content_id=r.content_id AND part.epoch=r.epoch AND p.conversation_id=$2
			  AND (part.payload->'metadata'->>'conversation_id'=$2
			    OR (COALESCE(part.payload->'metadata'->>'conversation_id','')=''
			      AND (part.payload->>'capture_start')::double precision <= p.capture_end_s+120
			      AND (part.payload->>'capture_end')::double precision >= p.capture_start_s-120)))`, uid, conversation)
	return err
}

func retryPurge(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	_, err := tx.Exec(ctx, `UPDATE session_privacy_purges SET retry_at=clock_timestamp()+interval '30 seconds'
		WHERE uid=$1 AND conversation_id=$2`, uid, conversation)
	return err
}

// purgeChunksSQL lists one page of a conversation's chunks. Each branch is
// keyed by the owner, so neither joins nor sorts the whole chunk table; an OR
// across a LEFT JOIN did both and spilled to disk on every page.
const purgeChunksSQL = `SELECT chunk_key FROM (
	SELECT c.chunk_key FROM sessions s JOIN session_chunks c USING (uid,session_id) WHERE s.` + matchesPurge + `
	UNION
	SELECT c.chunk_key FROM session_chunks c WHERE c.uid=$1 AND c.session_id IS NULL AND c.state='silent'
		AND c.metadata->>'conversation_id'=$2
) page ORDER BY chunk_key LIMIT $3`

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

// A chunk row is the only evidence of what its month's reservation holds for it
// (sessionstore's settleReservedSQL), so the row that goes gives back what it did
// not use: all of it when nothing was transcribed. The amount is
// checked and capped at a chunk's length, so an odd row can never stop a deletion.
const returnReservedSQL = `UPDATE session_audio_reservations r
			SET seconds=GREATEST(0,r.seconds-GREATEST(0,CASE WHEN jsonb_typeof(removed.metadata->'free_reserved')='number' THEN LEAST((removed.metadata->'free_reserved')::numeric,7200)::float8 ELSE 0 END
				-CASE WHEN removed.state='complete' THEN COALESCE(removed.speech_seconds,0) ELSE 0 END))
			FROM removed WHERE r.uid=$1 AND r.request_key='monthly:'||(removed.metadata->>'free_period')
			AND NOT removed.metadata ? 'free_settled'`

func purgeObjects(ctx context.Context, tx pgx.Tx, uid, conversation string, remove func(context.Context, string, string) error) (bool, error) {
	if conversation == "" {
		err := remove(ctx, uid, "")
		return err == nil, err
	}
	const pageSize = 16
	rows, err := tx.Query(ctx, purgeChunksSQL, uid, conversation, pageSize)
	if err != nil {
		return false, err
	}
	keys, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return false, err
	}
	for _, key := range keys {
		if err := purgeOriginals(ctx, tx, uid, key, remove); err != nil {
			return false, err
		}
		if err := remove(ctx, uid, key); err != nil {
			return false, err
		}
		if _, err := tx.Exec(ctx, savePurgeReceiptSQL, uid, key); err != nil {
			return false, err
		}
		// The standalone ID fences only the initiating chunk. Preserve exact
		// replay evidence for each additional key as its last mapping goes
		// away. Finished, rangeless fences never dispatch a conversation purge.
		k := session.IdempotencyKey(key)
		if _, err := tx.Exec(ctx, `WITH removed AS (
			DELETE FROM session_chunks WHERE uid=$1 AND chunk_key=$2 RETURNING session_id,kind,state,speech_seconds,metadata
			), returned AS (`+returnReservedSQL+`)
			INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at)
			SELECT $1,$3,clock_timestamp(),clock_timestamp() FROM removed
			WHERE kind='external_upload' AND session_id=$4 AND session_id<>$5
			ON CONFLICT DO NOTHING`, uid, key, k.ReplayFence(), conversation, k.SessionID()); err != nil {
			return false, err
		}
	}
	return len(keys) < pageSize, nil
}

func finishPurge(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	if _, err := tx.Exec(ctx, "DELETE FROM sessions WHERE "+matchesPurge, uid, conversation); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, `DELETE FROM session_record_retention WHERE uid=$1 AND ($2='' OR conversation_id=$2)`, uid, conversation); err != nil {
		return err
	}
	if conversation == "" {
		if _, err := tx.Exec(ctx, "DELETE FROM session_chunks WHERE uid=$1", uid); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, "DELETE FROM session_external_receipts WHERE uid=$1", uid); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, "DELETE FROM owner_usage WHERE uid=$1", uid); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, "DELETE FROM session_privacy_purges WHERE uid=$1 AND conversation_id<>''", uid); err != nil {
			return err
		}
	}
	_, err := tx.Exec(ctx, `UPDATE session_privacy_purges SET finished_at=clock_timestamp()
		WHERE uid=$1 AND conversation_id=$2`, uid, conversation)
	return err
}

// PendingAges separates deletion requests from refused staging cleanup.
type PendingAges struct {
	Account, Conversation, Staging time.Duration
}

// Oldest is the age behind the existing alert gauge.
func (a PendingAges) Oldest() time.Duration {
	return max(a.Account, a.Conversation, a.Staging)
}

// OldestPendingAge reports the age of the oldest unfinished purge of any kind.
func (s Store) OldestPendingAge(ctx context.Context) (time.Duration, error) {
	ages, err := s.OldestPendingAges(ctx)
	return ages.Oldest(), err
}

// OldestPendingAges keeps the original age clocks and reads all kinds at one snapshot.
func (s Store) OldestPendingAges(ctx context.Context) (PendingAges, error) {
	var account, conversation, staging float64
	err := s.pool.QueryRow(ctx, `SELECT
 GREATEST(0,extract(epoch FROM statement_timestamp()-min(enqueued_at) FILTER (WHERE conversation_id='')))::float8,
 GREATEST(0,extract(epoch FROM statement_timestamp()-min(enqueued_at) FILTER (WHERE conversation_id<>'')))::float8,
 GREATEST(0,extract(epoch FROM statement_timestamp()-(SELECT min(settled_at) FROM session_chunks WHERE staging_purge_at IS NOT NULL)))::float8
 FROM session_privacy_purges WHERE finished_at IS NULL`).Scan(&account, &conversation, &staging)
	return PendingAges{
		Account:      time.Duration(account * float64(time.Second)),
		Conversation: time.Duration(conversation * float64(time.Second)),
		Staging:      time.Duration(staging * float64(time.Second)),
	}, err
}
