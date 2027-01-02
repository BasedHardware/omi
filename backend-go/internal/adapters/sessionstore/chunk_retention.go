package sessionstore

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	// RetentionFloor is the shortest age at which a settled chunk row may be deleted. A phone may still be
	// retrying, a saver or a person may still be repairing anything younger.
	RetentionFloor = 14 * 24 * time.Hour
	// MaxRetentionRows bounds the rows and locks one batch may take.
	MaxRetentionRows = 1000

	// retentionBlocks is how much of the table one batch reads: 8 MB.
	retentionBlocks = 1000
	// The bucket deletes staged audio, and the phone's original file beside it, by age: after at most 21 days
	// until the rule goes back to 7 on January 27, 2027 (batchobjects.CheckStagingLifecycle), plus a day for
	// GCS to act. Until then the row is the only way a deleted conversation finds its copies. Audio written
	// during session.LockedUploads can stay for 60 days. sessionprivacy.refreshOwnersSQL allows the same times.
	longCopyLife   = 22 * 24 * time.Hour
	shortCopyLife  = 8 * 24 * time.Hour
	lockedCopyLife = 62 * 24 * time.Hour
)

// ErrRetentionSetting refuses a prune that could reach recent audio or take an unbounded batch.
var ErrRetentionSetting = errors.New("chunk retention must keep at least 14 days and take 1 to 1000 rows at a time")

// ErrRetentionSchema refuses to prune while a table that could hold a row back is missing.
var ErrRetentionSchema = errors.New("chunk retention needs the recording and session privacy tables")

// prunableAudioStates are final: no saver, retry or setting asks for the piece's audio again. The other states
// are either looked at again (no_retained_text, conflict, row_sync_off, unlisted_card and no state at all) or
// belong to an erasure (gone).
func prunableAudioStates() []string {
	return []string{"saved", "no_words", "staged_missing", "sync_off", "unsupported_protection"}
}

// RetentionPolicy says which settled chunk rows one batch may delete.
type RetentionPolicy struct {
	// Age is how long a row stays after its last change. The life of its stored audio can extend that.
	Age time.Duration
	// Rows is the most one batch deletes.
	Rows int
	// DryRun counts what a batch would delete. It takes no locks and changes nothing.
	DryRun bool
	// StatementTimeout bounds each statement.
	StatementTimeout time.Duration
}

func (p RetentionPolicy) check() error {
	if p.Age < RetentionFloor || p.Rows < 1 || p.Rows > MaxRetentionRows || p.StatementTimeout < time.Millisecond {
		return ErrRetentionSetting
	}
	return nil
}

// RetentionCursor is a place in the table's storage order. It lives in memory: a restart begins a new walk,
// which is safe because every batch decides from the rows alone.
type RetentionCursor struct {
	place  string
	blocks int64
	block  int64
}

// RetentionBatch counts one batch. It names no row.
type RetentionBatch struct {
	// Eligible rows passed every check. A deleting batch leaves those that something else had locked.
	Eligible, Deleted int
	// Done means the walk reached the end of the table. The next batch starts a new one.
	Done bool
}

// prunableChunk is what the row alone must show. Parameters: $1 age, $2 life of a stored copy, $3 life of a
// locked one, $4 and $5 the locked hours, $6 the final audio states, all in seconds or plain values.
//
// staging_purge_at is the time a deletion of the stored copy is DUE. sessionprivacy clears it, with object_uri,
// once the copy is gone, so a row that still has it owes a deletion. Copies under session-held and unfinished
// coldline copies have no age rule and are found only through the row (sessionprivacy.PurgeHeld).
// Metadata keeps what a settlement, a server-held backfill, a phone retry or the rescue budget still reads.
// journal_generation is no longer written, but a delete is final: an old row that carries it stays.
const prunableChunk = `c.kind='external_upload' AND c.state='complete' AND c.session_id IS NOT NULL
 AND c.audio_state=ANY($6::text[]) AND c.settled_at IS NOT NULL AND c.lease_until IS NULL
 AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
 AND c.retention_ambiguous IS NOT TRUE
 AND (c.object_uri IS NULL OR c.object_uri NOT LIKE '%/session-held/owners/%')
 AND NOT COALESCE(c.metadata ?| (` + serverHeldKeys + `
  || ARRAY['journal_generation','coldline_intent','speech_due','second_error_due','phone_retry','phone_retry_blocked']),false)
 AND NOT COALESCE(c.metadata ? 'free_reserved' AND NOT c.metadata ? 'free_settled',false)
 AND NOT COALESCE(c.metadata @> '` + recoveredMark + `',false)
 AND GREATEST(c.received_at,c.settled_at)<statement_timestamp()-$1::float8*interval '1 second'
 AND GREATEST(c.received_at,` + copyWritten + `)<statement_timestamp()-$2::float8*interval '1 second'
 AND (GREATEST(c.received_at,` + copyWritten + `)<statement_timestamp()-$3::float8*interval '1 second'
  OR NOT (c.received_at>=$4 AND c.received_at<$5 OR ` + copyWritten + `>=$4 AND ` + copyWritten + `<$5))
 AND NOT EXISTS (SELECT FROM session_external_parts part WHERE part.uid=c.uid AND part.chunk_key=c.chunk_key)`

// finishedSession is what the chunk's session and its owner must show: published in full, its notes settled,
// no save owed, quiet for the whole window, and nothing else of it waiting, failed or held. A deleted session
// belongs to its purge. It reads each session once, however many of its chunks are on the page.
const finishedSession = `s.kind='external_upload' AND s.deleted_at IS NULL AND s.empty_at IS NULL
 AND COALESCE(s.conversation_id,'')<>'' AND s.summary_at IS NOT NULL
 AND s.dirty_since IS NULL AND s.revision>0 AND s.flushed=s.revision AND s.audio_retry_at IS NULL
 AND GREATEST(s.last_chunk_at,s.last_result_at)<statement_timestamp()-$1::float8*interval '1 second'
 AND NOT EXISTS (SELECT FROM session_owner_privacy o WHERE o.uid=s.uid AND (o.refused OR o.deleting OR o.purge_staging))
 AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
  AND (p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))
   OR p.conversation_id='' AND p.finished_at IS NULL))
 AND NOT EXISTS (SELECT FROM session_record_retention r WHERE r.uid=s.uid AND r.blocked
  AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))
 AND NOT EXISTS (SELECT FROM recordings r WHERE r.uid=s.uid AND r.deadline_at IS NOT NULL
  AND (r.session_id=s.session_id OR r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))))
 AND NOT EXISTS (SELECT FROM session_chunks other WHERE other.uid=s.uid AND other.session_id=s.session_id
  AND other.state<>'complete')`

// The page is read in storage order, so the walk needs no index and never sorts the table. $7 and $8 bound it.
const prunableSQL = `WITH page AS MATERIALIZED (
 SELECT c.ctid AS place,c.uid,c.chunk_key,c.session_id FROM session_chunks c
 WHERE c.ctid>$7::text::tid AND c.ctid<$8::text::tid AND ` + prunableChunk + `
), owned AS MATERIALIZED (SELECT DISTINCT uid,session_id FROM page
), settled AS MATERIALIZED (
 SELECT s.uid,s.session_id FROM owned CROSS JOIN LATERAL (
  SELECT uid,session_id,kind,conversation_id,target_conversation_id,deleted_at,empty_at,summary_at,dirty_since,
   revision,flushed,audio_retry_at,last_chunk_at,last_result_at FROM sessions WHERE uid=owned.uid AND session_id=owned.session_id LIMIT 1) s WHERE ` + finishedSession + `
)
SELECT place::text,uid,chunk_key,session_id FROM page JOIN settled USING(uid,session_id) ORDER BY page.place LIMIT $9`

// A publication, an admission and a purge all take the session row first. Skip a session that one of them has.
const lockPrunableSQL = `SELECT s.uid,s.session_id FROM sessions s
 JOIN (SELECT DISTINCT uid,session_id FROM unnest($1::text[],$2::text[]) k(uid,session_id)) k USING(uid,session_id)
 ORDER BY s.uid,s.session_id FOR NO KEY UPDATE OF s SKIP LOCKED`

// A second statement sees what was committed before the locks, and checks everything again.
//
// A receipt counts its chunk rows, so each one keeps the number of its own that went, as a purge does
// (sessionprivacy.savePurgeReceiptSQL). These were all published, and none holds a server-held debit.
const pruneSQL = `WITH settled AS MATERIALIZED (
 SELECT s.uid,s.session_id FROM unnest($9::text[],$10::text[]) k(uid,session_id)
 JOIN sessions s USING(uid,session_id) WHERE ` + finishedSession + `
), victim AS MATERIALIZED (
 SELECT c.uid,c.chunk_key FROM unnest($7::text[],$8::text[]) k(uid,chunk_key)
 JOIN session_chunks c USING(uid,chunk_key) JOIN settled ON settled.uid=c.uid AND settled.session_id=c.session_id
 WHERE ` + prunableChunk + ` ORDER BY c.uid,c.chunk_key FOR UPDATE OF c SKIP LOCKED
), removed AS (
 DELETE FROM session_chunks c USING victim WHERE c.uid=victim.uid AND c.chunk_key=victim.chunk_key
 RETURNING c.uid,c.chunk_key,c.upload_ids
), named AS (
 SELECT r.uid,r.content_id,r.epoch,count(*) AS gone FROM (SELECT DISTINCT uid FROM removed) owner
 JOIN session_external_receipts r USING(uid) CROSS JOIN LATERAL unnest(r.keys) k(chunk_key)
 JOIN removed ON removed.uid=r.uid AND removed.chunk_key=k.chunk_key AND r.handle=ANY(removed.upload_ids)
 GROUP BY r.uid,r.content_id,r.epoch
), counted AS (
 UPDATE session_external_receipts r SET purged_count=COALESCE(r.purged_count,0)+named.gone
 FROM named WHERE r.uid=named.uid AND r.content_id=named.content_id AND r.epoch=named.epoch)
SELECT count(*) FROM removed`

type prunable struct{ Place, UID, Key, Session string }

// PruneChunks deletes, or in a dry run counts, one bounded batch of chunk rows that nothing needs any more, and
// moves the cursor past the part of the table it read. The conversation keeps its words: a later publication
// replaces only the lines of chunks that still have a row. The caller runs one walk at a time for the fleet.
//
// A batch that fails changes nothing. The cursor still moves on, so one owner whose rows time out cannot stop
// the walk, and the next walk tries them again. Ages are compared with the database's clock. now only picks
// the bucket's age rule.
func (s *Store) PruneChunks(ctx context.Context, conn *pgx.Conn, now time.Time, at *RetentionCursor, policy RetentionPolicy) (RetentionBatch, error) {
	var batch RetentionBatch
	if err := policy.check(); err != nil {
		return batch, err
	}
	if at.place == "" {
		if err := startRetention(ctx, conn, at); err != nil {
			return batch, err
		}
	}
	from, end := at.place, at.block+retentionBlocks
	at.place, at.block = tid(end), end
	batch.Done = end >= at.blocks
	mode := pgx.TxOptions{}
	if policy.DryRun {
		mode.AccessMode = pgx.ReadOnly
	}
	err := pgx.BeginTxFunc(ctx, conn, mode, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, fmt.Sprintf("SET LOCAL statement_timeout=%d; SET LOCAL lock_timeout='500ms'; SET LOCAL jit=off",
			policy.StatementTimeout.Milliseconds())); err != nil {
			return err
		}
		args := s.retentionArgs(now, policy.Age)
		rows, err := tx.Query(ctx, prunableSQL, append(args, from, tid(end), policy.Rows)...)
		if err != nil {
			return err
		}
		found, err := pgx.CollectRows(rows, pgx.RowToStructByPos[prunable])
		if err != nil {
			return err
		}
		if len(found) == policy.Rows {
			// The batch is full. The next one reads the rest of this page.
			at.place, at.block, batch.Done = found[len(found)-1].Place, end-retentionBlocks, false
		}
		batch.Eligible = len(found)
		if policy.DryRun || len(found) == 0 {
			return nil
		}
		batch.Deleted, err = prune(ctx, tx, args, found)
		return err
	})
	if err != nil {
		batch.Eligible, batch.Deleted = 0, 0
	}
	if batch.Done {
		*at = RetentionCursor{}
	}
	return batch, err
}

func startRetention(ctx context.Context, conn *pgx.Conn, at *RetentionCursor) error {
	var ready bool
	var blocks int64
	if err := conn.QueryRow(ctx, `SELECT to_regclass('recordings') IS NOT NULL AND to_regclass('session_privacy_purges') IS NOT NULL
 AND to_regclass('session_owner_privacy') IS NOT NULL AND to_regclass('session_record_retention') IS NOT NULL,
 pg_relation_size('session_chunks')/current_setting('block_size')::bigint`).Scan(&ready, &blocks); err != nil {
		return err
	}
	if !ready {
		return ErrRetentionSchema
	}
	*at = RetentionCursor{place: tid(0), blocks: blocks}
	return nil
}

// copyLife is how long the bucket may keep a copy that no lock protects.
func copyLife(now time.Time) time.Duration {
	if now.Before(time.Date(2027, 1, 28, 0, 0, 0, 0, time.UTC)) {
		return longCopyLife
	}
	return shortCopyLife
}

func (s *Store) retentionArgs(now time.Time, age time.Duration) []any {
	args := []any{age.Seconds(), copyLife(now).Seconds(), lockedCopyLife.Seconds(), s.locked.From, s.locked.Until, prunableAudioStates()}
	return slices.Clip(args)
}

func prune(ctx context.Context, tx pgx.Tx, args []any, found []prunable) (int, error) {
	owners, keys, sessions := make([]string, len(found)), make([]string, len(found)), make([]string, len(found))
	for i, row := range found {
		owners[i], keys[i], sessions[i] = row.UID, row.Key, row.Session
	}
	rows, err := tx.Query(ctx, lockPrunableSQL, owners, sessions)
	if err != nil {
		return 0, err
	}
	var lockedOwners, lockedSessions []string
	var owner, id string
	if _, err = pgx.ForEachRow(rows, []any{&owner, &id}, func() error {
		lockedOwners, lockedSessions = append(lockedOwners, owner), append(lockedSessions, id)
		return nil
	}); err != nil || len(lockedOwners) == 0 {
		return 0, err
	}
	var deleted int
	err = tx.QueryRow(ctx, pruneSQL, append(args, owners, keys, lockedOwners, lockedSessions)...).Scan(&deleted)
	return deleted, err
}
