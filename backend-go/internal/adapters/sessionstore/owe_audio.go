package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// Earlier settlements deleted the staged copy but kept its object URI. While storage is off nothing is
// saved, so those copies are counted apart: a run after the owner turns it on again can mark them.
const audioEligibility = `CASE
 WHEN c.settled_at<'2026-12-23 04:29:00+00'::timestamptz THEN 'copy_not_kept'
 WHEN s.deleted_at IS NOT NULL OR s.empty_at IS NOT NULL THEN 'deleted'
 WHEN c.staging_purge_at IS NOT NULL THEN 'erasing'
 WHEN c.audio_state IN ('sync_off','row_sync_off','unsupported_protection') THEN 'refused'
 WHEN s.kind<>'external_upload' OR COALESCE(s.conversation_id,'')='' OR s.flushed<=0
   OR NOT (` + unsavedAudio + `) THEN 'unavailable'
 WHEN c.audio_state IS NOT NULL THEN 'settled'
 WHEN EXISTS (
   SELECT FROM unnest(ARRAY[s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')]) k(id)
   WHERE (SELECT r.blocked FROM session_record_retention r WHERE r.uid=s.uid AND r.conversation_id=k.id))
   THEN 'deleted'
 WHEN EXISTS (
   SELECT FROM unnest(ARRAY['',s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')]) k(id)
   WHERE (SELECT p.conversation_id<>'' OR p.finished_at IS NULL FROM session_privacy_purges p
          WHERE p.uid=s.uid AND p.conversation_id=k.id))
   OR (SELECT p.deleting FROM session_owner_privacy p WHERE p.uid=s.uid) THEN 'erasing'
 WHEN (SELECT p.refused FROM session_owner_privacy p WHERE p.uid=s.uid)
   OR (SELECT p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0) FROM session_owner_privacy p WHERE p.uid=c.uid) THEN 'refused'
 WHEN NOT ` + storesAudio + ` THEN 'storage_off'
`

// Keep the range and predicate identical to session_audio_age_cover (migration 030). LIMIT includes
// one overflow sentinel. FETCH bounds the point lookups even for timestamp ties.
const audioWindowSQL = `DECLARE audio NO SCROLL CURSOR FOR
 SELECT c.uid,c.chunk_key,c.session_id,` + copyWritten + ` AS written,
 COALESCE(s.last_result_at,s.last_chunk_at),` + audioEligibility + `
 WHEN s.audio_retry_at IS NOT NULL THEN 'marked' ELSE '' END
 FROM session_chunks c CROSS JOIN LATERAL (
 SELECT session_id,uid,kind,conversation_id,target_conversation_id,flushed,deleted_at,
   empty_at,audio_retry_at,last_result_at,last_chunk_at FROM sessions
   WHERE uid=c.uid AND session_id=c.session_id LIMIT 1) s
 WHERE c.state='complete' AND c.result IS NOT NULL AND c.object_uri IS NOT NULL
 AND c.staging_purge_at IS NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
 AND (c.audio_state IS NULL OR c.audio_state IN ('no_retained_text','conflict','row_sync_off','unlisted_card'))
 AND ` + copyWritten + ` >= $1 AND ` + copyWritten + ` < $2
 ORDER BY written LIMIT 50001`

const audioLockSQL = `SELECT FROM sessions WHERE uid=$1 AND session_id=$2 AND audio_retry_at IS NULL FOR NO KEY UPDATE`

// A second statement sees changes committed while we waited for publication.
// Recheck the exact piece we counted, including its original copy timestamp.
const audioMarkSQL = `UPDATE sessions s SET audio_retry_at=$4 FROM session_chunks c
 WHERE s.uid=$1 AND s.session_id=$2 AND s.audio_retry_at IS NULL
 AND c.uid=$1 AND c.chunk_key=$5 AND c.session_id IS NOT NULL AND ` + copyWritten + `=$6
 AND ` + copyWritten + ` > $3 AND (` + audioEligibility + ` ELSE '' END)='' RETURNING 1`

const audioUndoSQL = `WITH chosen AS MATERIALIZED (
 SELECT ctid FROM sessions WHERE audio_retry_at=$1 AND deleted_at IS NULL
 LIMIT $2 FOR NO KEY UPDATE)
 UPDATE sessions s SET audio_retry_at=NULL FROM chosen
 WHERE s.ctid=chosen.ctid AND s.audio_retry_at=$1 RETURNING 1`

type audioPiece struct {
	uid, key, id       string
	written, published time.Time
	skip               string
}

// AudioRepair holds the private keys for one walk on the Job's dedicated connection.
type AudioRepair struct {
	Conn     *pgx.Conn
	last     int64
	pending  []audioPiece
	end      time.Time
	splits   []time.Time
	sessions map[[2]string]uint32
	owners   map[string]uint32
	Report   AudioReport
}

// Postgres can retain unflushed scan counters from earlier transactions
// on this connection. Take both readings in this transaction.
const audioReadsSQL = `SELECT COALESCE(sum(seq_tup_read+idx_tup_fetch),0)::bigint
 FROM pg_stat_xact_user_tables WHERE relname IN ('session_chunks','sessions','session_privacy_purges','session_owner_privacy','session_record_retention')`

func (a *AudioRepair) reads(ctx context.Context, tx pgx.Tx) error {
	var after int64
	if err := tx.QueryRow(ctx, audioReadsSQL).Scan(&after); err != nil {
		return err
	}
	n := after - a.last
	a.last = after
	a.Report.Rows += n
	if n >= 100000 {
		return errors.New("audio row budget exceeded")
	}
	return nil
}

func (a *AudioRepair) transaction(ctx context.Context, run func(pgx.Tx) error) error {
	return pgx.BeginFunc(ctx, a.Conn, func(tx pgx.Tx) error {
		if err := tx.QueryRow(ctx, audioReadsSQL).Scan(&a.last); err != nil {
			return err
		}
		if err := run(tx); err != nil {
			return err
		}
		return a.reads(ctx, tx)
	})
}

// The ordered plan streams. Each fetch visits at most 4096 chunks and
// at most eleven single-row session and privacy lookups per chunk.
func (a *AudioRepair) window(ctx context.Context, lo, hi time.Time) ([]audioPiece, error) {
	var pieces []audioPiece
	err := a.transaction(ctx, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, audioWindowSQL, lo, hi); err != nil {
			return err
		}
		for {
			rows, err := tx.Query(ctx, "FETCH 4096 FROM audio")
			if err != nil {
				return err
			}
			n := len(pieces)
			pieces, err = pgx.AppendRows(pieces, rows, func(r pgx.CollectableRow) (audioPiece, error) {
				var p audioPiece
				return p, r.Scan(&p.uid, &p.key, &p.id, &p.written, &p.published, &p.skip)
			})
			if err != nil || len(pieces)-n < 4096 {
				return err
			}
			if err = a.reads(ctx, tx); err != nil {
				return err
			}
		}
	})
	return pieces, err
}

// Mark locks in copy order and commits one bounded slice. Each lock
// and update pair uses a fresh READ COMMITTED snapshot in the same transaction.
func (a *AudioRepair) Mark(ctx context.Context, limit int, stamp, now time.Time) (int, error) {
	locks, updates := &pgx.Batch{}, &pgx.Batch{}
	pieces := a.pending[:min(limit, len(a.pending))]
	marked := 0
	for _, p := range pieces {
		locks.Queue(audioLockSQL, p.uid, p.id).Exec(func(tag pgconn.CommandTag) error {
			if tag.RowsAffected() == 1 {
				updates.Queue(audioMarkSQL, p.uid, p.id, oldestAudio(now), stamp, p.key, p.written).Exec(func(tag pgconn.CommandTag) error {
					marked += int(tag.RowsAffected())
					return nil
				})
			}
			return nil
		})
	}
	err := a.transaction(ctx, func(tx pgx.Tx) error {
		if err := tx.SendBatch(ctx, locks).Close(); err != nil || updates.Len() == 0 {
			return err
		}
		return tx.SendBatch(ctx, updates).Close()
	})
	if err != nil {
		return 0, err
	}
	a.pending = a.pending[len(pieces):]
	if len(a.pending) == 0 {
		a.pending = nil
		a.Report.Next = a.end
	}
	return marked, nil
}

// Undo leaves a saver lease or a later publication untouched.
func (a *AudioRepair) Undo(ctx context.Context, limit int, stamp time.Time) (int, error) {
	var n int
	err := a.transaction(ctx, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, audioUndoSQL, stamp, limit)
		n = int(tag.RowsAffected())
		return err
	})
	return n, err
}
