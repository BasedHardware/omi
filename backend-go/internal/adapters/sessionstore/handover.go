package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"strings"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A chunk the GPU cannot transcribe moves to the vendor routes on the same row.
// gpu_handover holds its speech spans and marks it for life, so it is handed over at most once and
// gets at most one Modulate and one Soniox send.
const handedOver = "COALESCE(c.metadata ? 'gpu_handover',false)"

// HandoverGPU acts on a terminal GPU failure under its live reservation: a
// reported terminal failure, or one that used the last attempt. spans is the
// speech to transcribe; nil settles the chunk as complete with no words. False
// means nothing changed and the caller keeps its ordinary failure path.
func (s *Store) HandoverGPU(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, maxAttempts int, terminal bool, spans []session.SpeechSpan) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var moved *string
	if spans != nil {
		raw, err := json.Marshal(spans)
		if err != nil {
			return false, err
		}
		moved = new(string(raw))
	}
	var handles []string
	err := s.pool.QueryRow(ctx, `UPDATE session_chunks c SET
		state=CASE WHEN $6::jsonb IS NULL THEN 'complete' ELSE 'pending' END,
		route=CASE WHEN $6::jsonb IS NULL THEN c.route ELSE 'modulate' END,
		settled_at=CASE WHEN $6::jsonb IS NULL THEN statement_timestamp() END,
		reservation=CASE WHEN $6::jsonb IS NULL THEN c.reservation END,
		reserved_at=CASE WHEN $6::jsonb IS NULL THEN c.reserved_at END,
		authorized_at=CASE WHEN $6::jsonb IS NULL THEN c.authorized_at END,
		attempts=CASE WHEN $6::jsonb IS NULL THEN c.attempts ELSE 0 END,
		lease_until=NULL,ready_at=statement_timestamp(),
		metadata=CASE WHEN $6::jsonb IS NULL THEN c.metadata
			ELSE (COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',$6::jsonb) END
		FROM sessions s
		WHERE c.route='gpu' AND ($5 OR c.attempts >= $4) AND `+liveComputeReservation+` AND `+visibleSession+`
		RETURNING CASE WHEN c.kind='external_upload' THEN c.upload_ids END`,
		a.Tenant(), key, token, maxAttempts, terminal, moved).Scan(&handles)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if moved != nil {
		s.observeHandoverTo("modulate")
		return true, nil
	}
	s.observeHandoverTo("no_speech")
	if s.observeRoute != nil {
		s.observeRoute(session.GPU, "settled")
	}
	if len(handles) > 0 && s.ReceiptCandidates != nil {
		s.ReceiptCandidates(ctx, a.Tenant(), handles)
	}
	if s.ObserveCompleted != nil {
		s.ObserveCompleted("complete", 1)
	}
	return true, nil
}

// HandoverSoniox gives a handed-over chunk its one Soniox send after Modulate
// answered with no words. FailVendor covers a failed send.
func (s *Store) HandoverSoniox(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks c SET state='pending',route='soniox',attempts=0,reservation=NULL,reserved_at=NULL,
			lease_until=NULL,authorized_at=NULL,ready_at=statement_timestamp()
		FROM sessions s
		WHERE c.route='modulate' AND c.authorized_at IS NOT NULL AND `+handedOver+` AND `+liveComputeReservation+` AND `+visibleSession, a.Tenant(), key, token)
	if tag.RowsAffected() == 1 {
		s.observeHandoverTo("soniox")
	}
	return tag.RowsAffected() == 1, err
}

// reopenable is a chunk whose GPU failure left nothing transcribed. Only
// FailGPU leaves a failed GPU row unsettled: cancellation, erasure, deletion,
// privacy refusal, engine seals and allowance or lease expiry all stamp
// settled_at.
const reopenable = `c.state='failed' AND c.route='gpu' AND c.kind='external_upload' AND c.settled_at IS NULL
	AND s.uid=c.uid AND s.session_id=c.session_id AND ` + visibleSession

// expiredHold is an uploaded chunk that failed only because its out-of-minutes
// hold ran out. Expiry settles a held chunk at or after its deadline and keeps
// the deadline; a claim or release clears it, and every other failure of a held
// chunk settles it before its deadline or tombstones its session.
const expiredHold = `c.state='failed' AND c.kind='external_upload' AND c.allowance_deadline<=c.settled_at
	AND s.uid=c.uid AND s.session_id=c.session_id AND ` + visibleSession

// reopenWhere is the condition under which a new upload may reopen a failed
// chunk, or empty when no reopen is on.
func (s *Store) reopenWhere() string {
	var cases []string
	if s.SecondTranscriber {
		cases = append(cases, "("+reopenable+")")
	}
	if !s.DisableExpiredHoldReupload {
		cases = append(cases, "("+expiredHold+")")
	}
	if len(cases) == 0 {
		return ""
	}
	return "(" + strings.Join(cases, " OR ") + ")"
}

// Reopenable reports whether a new upload of this chunk's audio may reopen it,
// so intake knows to stage that audio again.
func (s *Store) Reopenable(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) (bool, error) {
	where := s.reopenWhere()
	if err := a.Err(); err != nil || where == "" {
		return false, err
	}
	_, err := s.checkedReopenable(ctx, a, key, where)
	if errors.Is(err, pgx.ErrNoRows) || errors.Is(err, session.ErrDeleted) {
		return false, nil
	}
	return err == nil, err
}

func (s *Store) checkedReopenable(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, where string) (*int64, error) {
	var generation *int64
	err := s.pool.QueryRow(ctx, `SELECT s.journal_generation FROM session_chunks c,sessions s
		WHERE c.uid=$1 AND c.chunk_key=$2 AND `+where, a.Tenant(), key).Scan(&generation)
	if err != nil {
		return nil, err
	}
	return generation, s.JournalOpen(ctx, a, generation)
}

// ReopenableUpload reports whether any chunk of an upload may be reopened. Its
// receipt is then withheld, so the phone's retry reaches admission.
func (s *Store) ReopenableUpload(ctx context.Context, a queue.Admitting, handle string) (bool, error) {
	where := s.reopenWhere()
	if err := a.Err(); err != nil || where == "" {
		return false, err
	}
	rows, err := s.pool.Query(ctx, `WITH c AS MATERIALIZED (SELECT uid,session_id,chunk_key,state,route,kind,settled_at,allowance_deadline
			FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])
		SELECT c.chunk_key FROM c,sessions s WHERE c.uid=$1 AND `+where, a.Tenant(), handle)
	if err != nil {
		return false, err
	}
	keys, err := pgx.CollectRows(rows, pgx.RowTo[session.IdempotencyKey])
	if err != nil {
		return false, err
	}
	for _, key := range keys {
		if ok, err := s.Reopenable(ctx, a, key); ok || err != nil {
			return ok, err
		}
	}
	return false, nil
}

// reopenFailed reopens the GPU-failed chunks intake staged again: those arrive
// pending while their row is still failed.
func (s *Store) reopenFailed(ctx context.Context, tx pgx.Tx, chunks []session.Chunk, out *admittedUpload) error {
	for i, row := range out.chunks {
		if row.State != session.Failed || chunks[i].State != session.Pending {
			continue
		}
		reopened, err := reopen(ctx, tx, chunks[i])
		if err != nil {
			return err
		}
		if !reopened {
			continue
		}
		if out.chunks[i], err = lookup(ctx, tx, row.UID, row.Key); err != nil {
			return err
		}
		out.inserted = true
		// A new compute admission: its earlier failure was already counted.
		out.routes = append(out.routes, session.GPU)
		s.observeHandoverTo("reopened")
	}
	return nil
}

// reopen hands a GPU-failed chunk to the vendor route with its new audio. The
// strict speech spans are unknown, so the vendor decides over the whole chunk.
// Its allowance decision stands from first admission, as for any replay.
func reopen(ctx context.Context, tx pgx.Tx, c session.Chunk) (bool, error) {
	return reopenWith(ctx, tx, c, `state='pending',route='modulate',object_uri=$3,object_generation=$4,
			attempts=0,authorized_at=NULL,ready_at=statement_timestamp(),staging_purge_at=NULL,staging_purge_if_refused_at=NULL,
			metadata=(COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',
				jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s)))`, reopenable)
}

// reopenExpiredHold returns a chunk whose hold expired to pending on its own
// route with its new audio. The caller stamps it as a new admission, so the
// owner's allowance is checked again and a held chunk gets a new deadline.
func reopenExpiredHold(ctx context.Context, tx pgx.Tx, c session.Chunk) (bool, error) {
	return reopenWith(ctx, tx, c, `state='pending',object_uri=$3,object_generation=$4,settled_at=NULL,allowance_deadline=NULL,
			lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,ready_at=statement_timestamp(),
			staging_purge_at=NULL,staging_purge_if_refused_at=NULL,
			metadata=COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('hold_reopened_at',statement_timestamp())`, expiredHold)
}

func reopenWith(ctx context.Context, tx pgx.Tx, c session.Chunk, set, where string) (bool, error) {
	tag, err := tx.Exec(ctx, `WITH reopened AS (
		UPDATE session_chunks c SET `+set+`
		FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND `+where+`
		RETURNING c.uid,c.session_id
	)
	UPDATE sessions s SET last_chunk_at=clock_timestamp(),empty_at=NULL,
		initialize_started_at=CASE WHEN s.empty_at IS NULL THEN s.initialize_started_at END
	FROM reopened r WHERE s.uid=r.uid AND s.session_id=r.session_id`, c.UID, c.Key, c.Object.URI, c.Object.Generation)
	return tag.RowsAffected() == 1, err
}
