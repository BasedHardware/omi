package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A refusal delivered before the deletion already dropped the leases and kept their end in the
// staging cleanup times. An owner without leased work starts at once.
const enqueueAccountPurge = `INSERT INTO session_privacy_purges(uid,conversation_id,retry_at)
	SELECT $1,'',GREATEST(clock_timestamp(),LEAST(clock_timestamp()+interval '15 minutes',
		COALESCE(max(GREATEST(lease_until,staging_purge_if_refused_at,staging_purge_at)),clock_timestamp())))
	FROM session_chunks WHERE uid=$1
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
			ON CONFLICT (uid,conversation_id) DO UPDATE SET inferred=false,retry_at=clock_timestamp(),wait_reason=NULL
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
	return s.AdmitPrepared(ctx, uid, func() ([]Capture, error) { return spans, nil }, gap, upload)
}

// PrepareCaptures selects the current page while the shared erasure lock is held.
type PrepareCaptures func() ([]Capture, error)

// AdmitPrepared keeps selection of surviving chunks, checking their capture
// fences and staging them on the same side of an owner purge.
func (s Store) AdmitPrepared(ctx context.Context, uid string, prepare PrepareCaptures, gap float64, upload func() error) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+ownerLockKey+")", uid); err != nil {
			return err
		}
		var spans []Capture
		if prepare != nil {
			var e error
			spans, e = prepare()
			if e != nil {
				return e
			}
		}
		blocked, err := pg.SessionUploadBlocked(ctx, tx, uid, spans, gap)
		if err != nil {
			return err
		}
		if blocked {
			owner, final, err := pg.SessionCaptureRefusal(ctx, tx, uid, spans, gap)
			if err != nil {
				return err
			}
			return session.PrivacyRefusal(owner, final)
		}
		return upload()
	})
}

const purgeDueSQL = `SELECT uid,conversation_id,fenced_at IS NOT NULL,inferred FROM session_privacy_purges
			WHERE finished_at IS NULL AND retry_at<=statement_timestamp()
			ORDER BY retry_at,enqueued_at LIMIT 1 FOR UPDATE SKIP LOCKED`

func waitPurgeSQL() string {
	return `UPDATE session_privacy_purges SET wait_reason=$1,retry_at=` + backoffSQL("enqueued_at") + `
		WHERE uid=$2 AND conversation_id=$3 AND finished_at IS NULL`
}

// purgeDeleted processes one deleted conversation or account.
func (s Store) purgeDeleted(ctx context.Context, e Eraser) (bool, error) {
	var uid, conversation string
	var found bool
	var wait error
	ctx, work := e.slice(ctx)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		var fenced, inferred bool
		err := tx.QueryRow(ctx, purgeDueSQL).Scan(&uid, &conversation, &fenced, &inferred)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		found = true
		if inferred {
			var deleted bool
			deleted, wait, err = s.verify(ctx, tx, e, uid, conversation)
			if err != nil || !deleted {
				return err
			}
		}
		// A failure after some chunks are gone keeps that progress.
		wait, err = s.runPurge(ctx, tx, uid, conversation, fenced, work)
		return err
	})
	work.end(ctx, err)
	if err == nil {
		err = wait
	}
	if err == nil || !found {
		return found, err
	}
	return s.settle(ctx, err, waitPurgeSQL(), uid, conversation)
}

// An inferred purge was queued because publication could not find the conversation. Only the
// conversation's own deletion or a finished account erase lets it erase. An account deletion that
// can still be cancelled proves neither. A live conversation keeps everything it has.
// A wait leaves the transaction usable, as in runPurge.
func (s Store) verify(ctx context.Context, tx pgx.Tx, e Eraser, uid, conversation string) (deleted bool, wait, err error) {
	if e.Verify == nil {
		return false, nil, errors.New("missing conversation authority")
	}
	verdict, err := e.Verify(ctx, uid, conversation)
	if err != nil {
		return false, nil, err
	}
	switch verdict {
	case VerdictDeleted:
		return true, nil, nil
	case VerdictOwnerDeleting:
		// Until it is fenced, a purge blocks every capture without a target. This one can wait
		// for days, so give it the recording's own range.
		_, err = tx.Exec(ctx, waitRangeSQL, uid, conversation)
		return false, errOwnerDeleting, err
	case VerdictLive:
		// Dropping the row would leave the session marked deleted with nothing to find it by.
		_, err = tx.Exec(ctx, waitRangeSQL, uid, conversation)
		return false, errRestore, err
	case VerdictUnknown:
	}
	return false, nil, errors.New("unknown conversation state")
}

func (s Store) purgeRefusedStaging(ctx context.Context, e Eraser) (bool, error) {
	var uid, key string
	var found bool
	ctx, work := e.slice(ctx)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		err := tx.QueryRow(ctx, `SELECT uid,chunk_key FROM session_chunks
			WHERE staging_purge_at<=statement_timestamp()
			ORDER BY staging_purge_at LIMIT 1 FOR UPDATE SKIP LOCKED`).Scan(&uid, &key)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		found = true
		// Lock ordering matches deletion cleanup. Try the owner lock to avoid a
		// deadlock with an owner notice that is already waiting for this row.
		locked, err := tryOwner(ctx, tx, uid)
		if err != nil {
			return err
		}
		if !locked {
			_, err = tx.Exec(ctx, `UPDATE session_chunks SET staging_purge_at=clock_timestamp()+interval '30 seconds',
				staging_wait_since=COALESCE(staging_wait_since,staging_purge_at)
				WHERE uid=$1 AND chunk_key=$2`, uid, key)
			return err
		}
		if err = work.permit(ctx, uid); err != nil {
			return err
		}
		if err = purgeOriginals(ctx, tx, uid, key, work.remove); err != nil {
			return err
		}
		if err = work.remove(ctx, uid, key); err != nil {
			return err
		}
		// Without its due time only audio_state still says that the owner had cloud sync off.
		_, err = tx.Exec(ctx, `UPDATE session_chunks SET staging_purge_at=NULL,staging_wait_reason=NULL,staging_wait_since=NULL,object_uri=NULL,object_generation=NULL,
			audio_state=CASE WHEN state='complete' AND audio_state IS DISTINCT FROM 'saved' THEN 'sync_off' ELSE audio_state END
			WHERE uid=$1 AND chunk_key=$2`, uid, key)
		return err
	})
	work.end(ctx, err)
	if err == nil || !found {
		return found, err
	}
	return s.settle(ctx, err, waitStagingSQL(), uid, key)
}

func waitStagingSQL() string {
	return `UPDATE session_chunks SET staging_wait_reason=$1,
		staging_wait_since=COALESCE(staging_wait_since,staging_purge_at),
		staging_purge_at=` + backoffSQL("COALESCE(staging_wait_since,staging_purge_at)") + `
		WHERE uid=$2 AND chunk_key=$3 AND staging_purge_at IS NOT NULL`
}

func tryOwner(ctx context.Context, tx pgx.Tx, uid string) (locked bool, err error) {
	err = tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock("+ownerLockKey+")", uid).Scan(&locked)
	return locked, err
}

// runPurge returns wait for an erase that stopped with the transaction still usable.
func (s Store) runPurge(ctx context.Context, tx pgx.Tx, uid, conversation string, fenced bool, work *slice) (wait, err error) {
	locked, err := tryOwner(ctx, tx, uid)
	if err != nil {
		return nil, err
	}
	if !locked {
		_, err = tx.Exec(ctx, `UPDATE session_privacy_purges SET retry_at=clock_timestamp()+interval '30 seconds'
			WHERE uid=$1 AND conversation_id=$2`, uid, conversation)
		return nil, err
	}
	if !fenced {
		return nil, fencePurge(ctx, tx, uid, conversation)
	}
	if conversation != "" {
		// Python sends a notice for every conversation its owner deletes. Without audio here there is
		// nothing to erase, so do not take the account's erase gate.
		var known bool
		if err = tx.QueryRow(ctx, knownPurgeSQL, uid, conversation).Scan(&known); err != nil {
			return nil, err
		}
		if !known {
			return nil, finishPurge(ctx, tx, uid, conversation)
		}
	}
	if err = work.permit(ctx, uid); err != nil {
		return err, nil
	}
	done, err := purgeObjects(ctx, tx, uid, conversation, work.remove)
	if errors.Is(err, ErrStorage) {
		return err, nil
	}
	if err != nil && !errors.Is(err, ErrMore) {
		return nil, err
	}
	if !done {
		// Let the rows that came due meanwhile go first.
		_, err = tx.Exec(ctx, `UPDATE session_privacy_purges SET retry_at=clock_timestamp() WHERE uid=$1 AND conversation_id=$2`, uid, conversation)
		return nil, err
	}
	if conversation != "" {
		if err = s.discardProvisional(ctx, tx, uid, conversation); err != nil {
			return nil, err
		}
	}
	return nil, finishPurge(ctx, tx, uid, conversation)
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
		err := s.DiscardProvisional(ctx, uid, item.ID, item.Device)
		if errors.Is(err, docstore.ErrOwnerDeleting) {
			return errors.Join(errOwnerDeleting, err)
		}
		if err != nil {
			return err
		}
	}
	return nil
}

const waitRangeSQL = `UPDATE session_privacy_purges p SET capture_start_s=s.capture_start_s,capture_end_s=s.capture_end_s
		FROM sessions s WHERE p.uid=$1 AND p.conversation_id=$2 AND p.capture_start_s IS NULL AND s.uid=p.uid AND s.conversation_id=$2`

const matchesPurge = "uid=$1 AND ($2='' OR conversation_id=$2 OR (conversation_id IS NULL AND (session_id=$2 OR target_conversation_id=$2)))"

// closedEdge takes back the join gap that captures are compared with. Audio beside a closed session
// belongs to another one, so only its own range stays refused. Half a second covers clock rounding.
const closedEdge = "CASE WHEN closed_at IS NULL THEN 0 ELSE 120.5 END"

func fencePurge(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	if _, err := tx.Exec(ctx, "UPDATE sessions SET deleted_at=clock_timestamp() WHERE deleted_at IS NULL AND "+matchesPurge, uid, conversation); err != nil {
		return err
	}
	// Existing external workers may still be returning results. Allow their
	// already-issued leases time to settle before clearing their chunk prefix.
	_, err := tx.Exec(ctx, `UPDATE session_privacy_purges SET fenced_at=clock_timestamp(),wait_reason=NULL,
		retry_at=GREATEST(clock_timestamp(), COALESCE((
			SELECT LEAST(COALESCE(max(c.lease_until),clock_timestamp()),clock_timestamp()+interval '15 minutes')
			FROM session_chunks c JOIN sessions s USING (uid,session_id)
			WHERE s.`+matchesPurge+`),clock_timestamp())),
		capture_start_s=CASE WHEN $2<>'' THEN (SELECT min(capture_start_s+`+closedEdge+`) FROM sessions WHERE `+matchesPurge+`) END,
		capture_end_s=CASE WHEN $2<>'' THEN (SELECT max(capture_end_s-`+closedEdge+`) FROM sessions WHERE `+matchesPurge+`) END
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

// purgeChunksSQL lists one page of a conversation's chunks. Each branch is
// keyed by the owner, so neither joins nor sorts the whole chunk table; an OR
// across a LEFT JOIN did both and spilled to disk on every page.
const purgeChunksSQL = `SELECT chunk_key FROM (
	SELECT c.chunk_key FROM sessions s JOIN session_chunks c USING (uid,session_id) WHERE s.` + matchesPurge + `
	UNION
	SELECT c.chunk_key FROM session_chunks c WHERE c.uid=$1 AND c.session_id IS NULL AND c.state='silent'
		AND c.metadata->>'conversation_id'=$2
) page ORDER BY chunk_key LIMIT $3`

const knownPurgeSQL = `SELECT EXISTS(SELECT FROM sessions WHERE ` + matchesPurge + `)
	OR EXISTS(SELECT FROM session_chunks WHERE uid=$1 AND session_id IS NULL AND state='silent' AND metadata->>'conversation_id'=$2)
	OR EXISTS(SELECT FROM session_record_retention WHERE uid=$1 AND conversation_id=$2)`

// Save the debit in the same transaction that removes its only evidence.
// The session is already fenced, so use its last flushed revision here.
const savePurgeReceiptSQL = `WITH part AS (
 SELECT c.metadata,c.speech_seconds,c.upload_ids,
 c.state='silent' OR (c.state='complete' AND (c.result IS NULL OR
 (s.conversation_id IS NOT NULL AND c.backfill_revision IS DISTINCT FROM 0 AND s.flushed >= COALESCE(c.backfill_revision,s.revision)))) AS projected
 FROM session_chunks c LEFT JOIN sessions s USING(uid,session_id)
 WHERE c.uid=$1 AND c.chunk_key=$2)
 UPDATE session_external_receipts r SET cancelled=r.cancelled OR NOT (` + onlyCovers + `),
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

// A conversation purge owns the last chance to count a pending file. DELETE
// and the publisher's conditional UPDATE serialize on the same chunk.
const countRemovedSQL = `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 SELECT $1,k||(metadata->>'free_period'),metadata->>'free_period','none',speech_seconds
 FROM removed CROSS JOIN unnest(ARRAY['speech:','metered:','fresh:']) AS k
 WHERE state='complete' AND metadata ? 'speech_due' AND metadata ? 'free_period'
 AND (k<>'fresh:' OR metadata->'fresh'='true'::jsonb)
 ON CONFLICT(uid,request_key) DO UPDATE SET seconds=session_audio_reservations.seconds+excluded.seconds`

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
	for i, key := range keys {
		if i > 0 && SliceSpent(ctx) {
			return false, nil
		}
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
			), returned AS (`+returnReservedSQL+`), counted AS (`+countRemovedSQL+`)
			INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at)
			SELECT $1,$3,clock_timestamp(),clock_timestamp() FROM removed
			WHERE kind='external_upload' AND session_id=$4 AND session_id<>$5
			ON CONFLICT DO NOTHING`, uid, key, k.ReplayFence(), conversation, k.SessionID()); err != nil {
			return false, err
		}
	}
	return len(keys) < pageSize, nil
}

func purgeRecordings(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	// Erasure must work before manual migration 028 and with the shadow disabled.
	// Probe independently so a missing table cannot abort the purge transaction.
	var rows, receipts bool
	if err := tx.QueryRow(ctx, `SELECT to_regclass('recordings') IS NOT NULL,
 to_regclass('recording_facts_applied') IS NOT NULL`).Scan(&rows, &receipts); err != nil {
		return err
	}
	if rows {
		// A shadow recording can be the only evidence of the deleted interval
		// when there was no Go session. Never infer a range from partial facts.
		if _, err := tx.Exec(ctx, `WITH erased AS (DELETE FROM recordings WHERE uid=$1 AND ($2='' OR conversation_id=$2 OR session_id=$2
 OR session_id IN (SELECT session_id FROM sessions WHERE `+matchesPurge+`))
 RETURNING capture_start_s,capture_end_s)
 UPDATE session_privacy_purges p SET capture_start_s=r.lo,capture_end_s=r.hi
 FROM (SELECT min(capture_start_s) lo,max(capture_end_s) hi FROM erased
       HAVING bool_and(capture_start_s>0 AND capture_end_s>capture_start_s)) r
 WHERE p.uid=$1 AND p.conversation_id=$2 AND $2<>'' AND p.capture_start_s IS NULL`, uid, conversation); err != nil {
			return err
		}
	}
	if receipts && conversation == "" {
		if _, err := tx.Exec(ctx, "DELETE FROM recording_facts_applied WHERE uid=$1", uid); err != nil {
			return err
		}
	}
	return nil
}

func finishPurge(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	if err := purgeRecordings(ctx, tx, uid, conversation); err != nil {
		return err
	}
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
	_, err := tx.Exec(ctx, `UPDATE session_privacy_purges SET finished_at=clock_timestamp(),wait_reason=NULL
		WHERE uid=$1 AND conversation_id=$2`, uid, conversation)
	return err
}

// CheckRecordingParts also rejects completed fences whose time bounds were
// lost. A late WAL cannot prove disjointness from an unknown deletion.
func CheckRecordingParts(ctx context.Context, tx pgx.Tx, uid string, spans []Capture) error {
	blocked, err := pg.SessionUploadBlocked(ctx, tx, uid, spans, 0)
	if err != nil {
		return err
	}
	if !blocked {
		err = tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_privacy_purges WHERE uid=$1
 AND (conversation_id='' OR (conversation_id NOT LIKE 'chunk/%'
      AND (capture_start_s IS NULL OR capture_end_s IS NULL))))`, uid).Scan(&blocked)
		if err != nil {
			return err
		}
	}
	if blocked {
		return errors.New("recording privacy fence")
	}
	return nil
}
