package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// RecoveryWalk lives only on the replica holding the recovery lock. A restart
// walks from the start. The chunk itself records every committed transition.
type RecoveryWalk struct {
	uid, key   string
	people     map[string]bool
	recordings map[[2]string]bool
	Skipped    bool // eligible during the walk, but unavailable under lock
	Pieces     int
	LeftOut    int  // recoverable, but their owner would see something new
	Seconds    map[string]float64
	Oldest     string
}

// People counts distinct owners in the walk.
func (w *RecoveryWalk) People() int { return len(w.people) }

// Recordings counts distinct owner and session pairs.
func (w *RecoveryWalk) Recordings() int { return len(w.recordings) }

// Limit BEFORE filtering. Return the high water mark even for an empty page.
const recoveryPage = `WITH page AS MATERIALIZED (
 SELECT uid,chunk_key,state='failed' AND authorized_at IS NOT NULL AND settled_at IS NOT NULL
 AND result IS NULL AND kind='external_upload' AND object_uri IS NOT NULL AND staging_purge_at IS NULL
 AND NOT COALESCE(metadata ? 'failure_reason',false) AS candidate
 FROM session_chunks WHERE (uid,chunk_key)>($1,$2) ORDER BY uid,chunk_key LIMIT 2048)
 SELECT uid,chunk_key,candidate FROM page WHERE candidate OR (uid,chunk_key)=(SELECT uid,chunk_key FROM page ORDER BY uid DESC,chunk_key DESC LIMIT 1)
 ORDER BY uid,chunk_key`

// Unlike paid release, even a partially drained sealed epoch stays closed.
const interrupted = ` FROM session_chunks c JOIN sessions s USING(uid,session_id)
 JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
 WHERE c.uid=$1 AND c.chunk_key=$2 AND c.state='failed' AND c.result IS NULL AND c.result_revision IS NULL
 AND c.authorized_at IS NOT NULL AND c.settled_at IS NOT NULL AND c.object_uri IS NOT NULL AND c.object_uri<>''
 AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
 AND NOT ` + parkedChunk + ` AND t.entitlement_check_at IS NULL
 AND s.journal_generation IS NULL AND c.backfill_revision IS NULL
 AND NOT COALESCE(c.metadata ?| ARRAY['failure_reason','journal_generation','journal_content','hold_content','vendor_job'],false)
 AND ` + visibleSession + ` AND ` + expiredFence + `
 AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.deleting)
 AND NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1))
 AND NOT EXISTS (SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked
 AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))
 AND (c.route='gpu' AND (c.attempts<$3 OR $4) OR ` + mayResend + `)`

// addsNothingNew is a conversation its owner already sees, with its one summary done.
// Words for anything else could add a conversation, notes, tasks or a notification.
const addsNothingNew = `(s.conversation_id IS NOT NULL AND s.empty_at IS NULL AND s.closed_at IS NULL AND s.revision>0
 AND (s.live OR s.summary_at IS NOT NULL))`

// A recovered chunk is marked phone_retry: if its owner edits the conversation before the
// words arrive, they stay with this session and start no new conversation.
const recoverSQL = `WITH due AS (
 SELECT c.uid,c.chunk_key,c.route,CASE WHEN c.route='gpu' AND c.attempts<$3 THEN 'gpu'
 WHEN c.route='gpu' THEN 'modulate' ELSE ` + otherVendor + ` END AS next` + interrupted + `
 AND ` + addsNothingNew + ` AND c.object_generation=$5 AND c.object_uri=$6 FOR UPDATE OF c SKIP LOCKED
 ), missing AS (
 UPDATE session_chunks c SET metadata=COALESCE(c.metadata,'{}'::jsonb)||'{"failure_reason":"staged_missing"}'::jsonb
 FROM due d WHERE NOT $7 AND c.uid=d.uid AND c.chunk_key=d.chunk_key
 ), reopened AS (
 UPDATE session_chunks c SET state='pending',route=d.next,reservation=NULL,reserved_at=NULL,lease_until=NULL,
 authorized_at=NULL,settled_at=NULL,paid=false,ready_at=statement_timestamp(),
 attempts=CASE WHEN d.next=d.route THEN c.attempts ELSE 0 END,
 metadata=(CASE WHEN d.next=d.route THEN COALESCE(c.metadata,'{}'::jsonb)
 WHEN d.route='gpu' THEN (COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',
 jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s)))
 ELSE COALESCE(c.metadata,'{}'::jsonb)||'{"vendor_resend":"recovered"}'::jsonb END)
 ||'{"phone_retry":true}'::jsonb||CASE WHEN c.paid AND NOT ` + byokChunk + ` THEN '{"recovery_metered":true}'::jsonb ELSE '{}'::jsonb END
 FROM due d WHERE $7 AND c.uid=d.uid AND c.chunk_key=d.chunk_key RETURNING c.uid,c.session_id)
 UPDATE sessions SET last_chunk_at=clock_timestamp()
 WHERE (uid,session_id) IN (SELECT uid,session_id FROM reopened)`

// ReopenInterrupted advances one bounded page on the advisory-lock connection.
// A zero budget is a read-only count. No storage calls run under row locks.
func (s *Store) ReopenInterrupted(ctx context.Context, conn *pgx.Conn, w *RecoveryWalk, attempts, budget int) (bool, error) {
	if _, err := conn.Exec(ctx, "SET statement_timeout='5s'"); err != nil {
		return false, err
	}
	rows, err := conn.Query(ctx, recoveryPage, w.uid, w.key)
	if err != nil {
		return false, err
	}
	type entry struct {
		UID, Key  string
		Candidate bool
	}
	page, err := pgx.CollectRows(rows, pgx.RowToStructByPos[entry])
	if err != nil {
		return false, err
	}
	for _, r := range page {
		if r.Candidate {
			changed, err := s.recoverOne(ctx, conn, w, r.UID, r.Key, attempts, budget > 0)
			if err != nil {
				return false, err
			}
			if changed && budget > 0 {
				budget--
				if budget == 0 {
					w.uid, w.key = r.UID, r.Key
					return false, nil
				}
			}
		}
		w.uid, w.key = r.UID, r.Key
	}
	return len(page) == 0, nil
}

func (s *Store) recoverOne(ctx context.Context, conn *pgx.Conn, w *RecoveryWalk, uid, key string, attempts int, apply bool) (bool, error) {
	c := session.Chunk{UID: uid, Key: session.IdempotencyKey(key)}
	var seconds float64
	var day string
	var quiet bool
	err := conn.QueryRow(ctx, `SELECT c.session_id,c.route,c.object_uri,c.object_generation,c.capture_end_s-c.capture_start_s,
 to_char(c.received_at AT TIME ZONE 'UTC','YYYY-MM-DD'),`+addsNothingNew+interrupted, uid, key, attempts, s.SecondTranscriber).Scan(&c.SessionID, &c.Route, &c.Object.URI, &c.Object.Generation, &seconds, &day, &quiet)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if !quiet {
		w.LeftOut++
		return false, nil
	}
	if apply {
		changed, applyErr := s.applyRecovery(ctx, conn, w, c, attempts)
		if applyErr != nil || !changed {
			return false, applyErr
		}
	}
	if w.people == nil {
		w.people = map[string]bool{}
		w.recordings = map[[2]string]bool{}
		w.Seconds = map[string]float64{}
	}
	w.people[uid] = true
	w.recordings[[2]string{uid, c.SessionID}] = true
	w.Pieces++
	w.Seconds[string(c.Route)] += seconds
	if w.Oldest == "" || day < w.Oldest {
		w.Oldest = day
	}
	return true, nil
}

// Lock the tenant before rechecking eligibility so a concurrent handback's
// engine seal is visible to the statement taking the chunk lock.
func (s *Store) applyRecovery(ctx context.Context, conn *pgx.Conn, w *RecoveryWalk, c session.Chunk, attempts int) (bool, error) {
	var changed bool
	err := s.queue.Tenant(ctx, c.UID, func(scope *queue.Scope) error {
		found, lookupErr := s.Copies.Stored(ctx, scope.Admitting(), []session.Chunk{c})
		if lookupErr != nil {
			return lookupErr
		}
		return pgx.BeginFunc(ctx, conn, func(tx pgx.Tx) error {
			var locked string
			if lockErr := tx.QueryRow(ctx, "SELECT uid FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE SKIP LOCKED", c.UID).Scan(&locked); lockErr != nil {
				return lockErr
			}
			tag, updateErr := tx.Exec(ctx, recoverSQL, c.UID, c.Key, attempts, s.SecondTranscriber, c.Object.Generation, c.Object.URI, found[0])
			changed = tag.RowsAffected() > 0
			if !changed && found[0] {
				w.Skipped = true
			}
			return updateErr
		})
	})
	if errors.Is(err, pgx.ErrNoRows) {
		w.Skipped = true
		return false, nil
	}
	if errors.Is(err, queue.ErrErased) {
		return false, nil
	}
	return changed, err
}
