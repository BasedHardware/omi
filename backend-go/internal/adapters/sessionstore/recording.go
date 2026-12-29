package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	projection "github.com/BasedHardware/omi/backend-go/internal/recording"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	sessionrules "github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// ApplyRecordingFact runs inside queue.Tenant. Privacy purge takes the exclusive
// side of this lock, so a prefetched document cannot recreate a purged span.
func (s *Store) ApplyRecordingFact(ctx context.Context, a queue.Admitting, span projection.SpanID, f projection.Fact) error {
	if err := a.Err(); err != nil {
		return err
	}
	uid := a.Tenant()
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid); err != nil {
			return err
		}
		var blocked bool
		if err := tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)
 OR EXISTS(SELECT FROM session_privacy_purges WHERE uid=$1 AND (conversation_id=$2
 OR (conversation_id<>'' AND conversation_id=$3) OR (conversation_id='' AND finished_at IS NULL)))`, uid, span, f.Session).Scan(&blocked); err != nil || blocked {
			return err
		}
		if f.ID != "" {
			if _, err := tx.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid); err != nil {
				return err
			}
			tag, err := tx.Exec(ctx, `INSERT INTO recording_facts_applied(uid,fact_id) VALUES($1,$2) ON CONFLICT DO NOTHING`, uid, f.ID)
			if err != nil || tag.RowsAffected() == 0 {
				return err
			}
		}
		return foldRecording(ctx, tx, uid, span, f)
	})
}

func foldRecording(ctx context.Context, tx pgx.Tx, uid string, span projection.SpanID, f projection.Fact) error {
	// Serialize even the first two observations of a span.
	if _, err := tx.Exec(ctx, `SELECT pg_advisory_xact_lock(hashtext($1),hashtext($2))`, uid, span); err != nil {
		return err
	}
	r := rules.Row{Owner: rules.OwnerID(uid), Span: span, Origin: rules.OriginID(span), Conversation: string(span), Engine: "python"}
	var deadline *time.Time
	err := tx.QueryRow(ctx, `SELECT capture_start_s,capture_end_s,origin_id,session_id,engine,state,owner_retries,audio_bytes,parts_rev,
 words_rev,shown_rev,reason,observed_at,deadline_at FROM recordings WHERE uid=$1 AND span_id=$2 FOR UPDATE`, uid, span).Scan(
		&r.CaptureStart, &r.CaptureEnd, &r.Origin, &r.Session, &r.Engine, &r.State, &r.OwnerRetries, &r.AudioBytes, &r.PartsRev, &r.WordsRev, &r.ShownRev, &r.Reason, &r.ObservedAt, &deadline)
	if err != nil && !errors.Is(err, pgx.ErrNoRows) {
		return err
	}
	r.DeadlineAt = stamp(deadline)
	next := rules.Next(r, f, f.At)
	if next == r {
		return nil
	}
	_, err = tx.Exec(ctx, `INSERT INTO recordings(uid,span_id,origin_id,conversation_id,session_id,engine,state,
 audio_bytes,parts_rev,words_rev,shown_rev,reason,observed_at,deadline_at,capture_start_s,capture_end_s)
 VALUES($1,$2,$3,$2,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)
 ON CONFLICT(uid,span_id) DO UPDATE SET capture_start_s=excluded.capture_start_s,capture_end_s=excluded.capture_end_s,origin_id=excluded.origin_id,session_id=excluded.session_id,
 engine=excluded.engine,state=excluded.state,audio_bytes=excluded.audio_bytes,parts_rev=excluded.parts_rev,
 words_rev=excluded.words_rev,shown_rev=excluded.shown_rev,reason=excluded.reason,
 observed_at=excluded.observed_at,deadline_at=excluded.deadline_at`, uid, span, next.Origin, next.Session, next.Engine, next.State,
		next.AudioBytes, next.PartsRev, next.WordsRev, next.ShownRev, next.Reason, next.ObservedAt, nonzero(next.DeadlineAt), next.CaptureStart, next.CaptureEnd)
	return err
}

// Observe only after the live transaction commits. A dark write failure must
// never fail or repeat a publication. No Firestore receipt for session revisions.
func (s *Store) observePublication(ctx context.Context, a queue.Admitting, row session.Session, at time.Time, state rules.State) {
	if s.RecordingFailure == nil || row.ConversationID == "" {
		return
	}
	call, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	fact := rules.Fact{CaptureStart: row.CaptureStart, CaptureEnd: row.CaptureEnd, Session: row.ID, Engine: "go", State: state, At: at, PartsRev: row.Revision, WordsRev: at.UnixMicro()}
	if err := s.ApplyRecordingFact(call, a, projection.SpanID(row.ConversationID), fact); err != nil {
		s.RecordingFailure()
	}
}

// GCRecordingFacts retires a bounded page after the outbox expiry window.
func (s *Store) GCRecordingFacts(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, `DELETE FROM recording_facts_applied WHERE (uid,fact_id) IN (
 SELECT uid,fact_id FROM recording_facts_applied WHERE applied_at<now()-interval '7 days'
 ORDER BY applied_at LIMIT 5000 FOR UPDATE SKIP LOCKED)`)
	return err
}

func (s *Store) observeFlush(ctx context.Context, a queue.Admitting, row session.Session, now time.Time, chunks []sessionrules.Captured[session.Chunk]) {
	if s.RecordingFailure == nil {
		return
	}
	state := rules.Silent
	for _, chunk := range chunks {
		if chunk.Value.SpeechSeconds > 0 {
			state = rules.WordsSaved
			break
		}
	}
	s.observePublication(ctx, a, row, now, state)
}

func (s *Store) commitEmpty(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session) error {
	if err := tx.Commit(ctx); err != nil {
		return err
	}
	s.observePublication(ctx, a, row, row.LastChunkAt, rules.Silent)
	return nil
}

// RecordingInstalled gates shadow observers at startup, after Ready checks the ledger.
func (s *Store) RecordingInstalled(ctx context.Context) bool {
	var installed bool
	err := s.pool.QueryRow(ctx, `SELECT to_regclass('recordings') IS NOT NULL
 AND to_regclass('recording_facts_applied') IS NOT NULL
 AND EXISTS (SELECT FROM schema_sessionstore WHERE name='028_recording.sql')`).Scan(&installed)
	return err == nil && installed
}

// A parked first piece has no compute wake. Include it until its binding exists.
const recordingTargets = publicationTargetsSQL + `
 UNION ALL (SELECT DISTINCT s.uid,s.session_id FROM sessions s JOIN session_chunks c USING(uid,session_id)
 JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
 WHERE s.conversation_id IS NULL AND s.empty_at IS NULL AND ` + visibleSession + ` AND ` + heldChunk + ` LIMIT $2) LIMIT $2`

func publishFailure(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, writer session.ConversationWriter) (bool, error) {
	var failed bool
	if err := tx.QueryRow(ctx, "SELECT EXISTS(SELECT FROM session_chunks WHERE uid=$1 AND session_id=$2 AND state='failed')", row.UID, row.ID).Scan(&failed); err != nil || !failed {
		return false, err
	}
	w, ok := writer.(RetryWriter)
	if !ok {
		return false, session.ErrInvalid
	}
	var now time.Time
	if err := tx.QueryRow(ctx, "SELECT clock_timestamp()").Scan(&now); err != nil {
		return false, err
	}
	if err := foldRecording(ctx, tx, row.UID, projection.SpanID(row.ConversationID), projection.Fact{Engine: "go", Session: row.ID, State: rules.Failed, At: now, CaptureStart: row.CaptureStart, CaptureEnd: row.CaptureEnd}); err != nil {
		return false, err
	}
	err := w.RecordingState(ctx, a, row, "failed")
	if errors.Is(err, session.ErrDeleted) {
		return true, endLost(ctx, tx, row, err)
	}
	if err != nil {
		return false, err
	}
	_, err = tx.Exec(ctx, "UPDATE sessions SET empty_at=clock_timestamp() WHERE uid=$1 AND session_id=$2", row.UID, row.ID)
	return true, err
}
