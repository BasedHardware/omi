package sessionstore

import (
	"context"
	"encoding/json"
	"errors"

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

// reopenable is a chunk that the GPU or its last vendor send failed, with nothing
// transcribed. Only FailGPU leaves a failed GPU row unsettled: cancellation,
// erasure, deletion, privacy refusal, engine seals and allowance or lease expiry
// all stamp settled_at. A vendor failure is known by its reason and reopens once,
// so that a phone's retries can't keep paying for audio no vendor can transcribe.
const reopenable = `c.state='failed' AND c.kind='external_upload' AND c.result IS NULL
	AND (c.route='gpu' AND c.settled_at IS NULL OR c.route IN ('modulate','soniox') AND NOT COALESCE(c.metadata ? 'reuploaded',false)
		AND COALESCE(c.metadata->>'failure_reason' IN ('refused','unresolved','no_words','lease_expired'),false))
	AND s.uid=c.uid AND s.session_id=c.session_id AND ` + visibleSession

// Reopenable reports whether a new upload of this chunk's audio may reopen it,
// so intake knows to stage that audio again.
func (s *Store) Reopenable(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) (bool, error) {
	if err := a.Err(); err != nil || !s.SecondTranscriber {
		return false, err
	}
	_, err := s.checkedReopenable(ctx, a, key)
	if errors.Is(err, pgx.ErrNoRows) || errors.Is(err, session.ErrDeleted) {
		return false, nil
	}
	return err == nil, err
}

func (s *Store) checkedReopenable(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) (*int64, error) {
	var generation *int64
	err := s.pool.QueryRow(ctx, `SELECT s.journal_generation FROM session_chunks c,sessions s
		WHERE c.uid=$1 AND c.chunk_key=$2 AND `+reopenable, a.Tenant(), key).Scan(&generation)
	if err != nil {
		return nil, err
	}
	return generation, s.JournalOpen(ctx, a, generation)
}

// ReopenableUpload reports whether any chunk of an upload may be reopened. Its
// receipt is then withheld, so the phone's retry reaches admission.
func (s *Store) ReopenableUpload(ctx context.Context, a queue.Admitting, handle string) (bool, error) {
	if err := a.Err(); err != nil || !s.SecondTranscriber {
		return false, err
	}
	rows, err := s.pool.Query(ctx, `WITH c AS MATERIALIZED (SELECT uid,session_id,chunk_key,state,route,kind,settled_at,result,metadata FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])
		SELECT c.chunk_key FROM c,sessions s WHERE c.uid=$1 AND `+reopenable, a.Tenant(), handle)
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

// reopenFailed reopens the failed chunks intake staged again: those arrive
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

// reopen starts a failed chunk again on the vendor route with its new audio and
// both sends. A chunk the GPU failed has no strict speech spans, so the vendor
// decides over the whole chunk.
// Its allowance decision stands from first admission, as for any replay.
func reopen(ctx context.Context, tx pgx.Tx, c session.Chunk) (bool, error) {
	tag, err := tx.Exec(ctx, `WITH reopened AS (
		UPDATE session_chunks c SET state='pending',route='modulate',object_uri=$3,object_generation=$4,
			attempts=0,reservation=NULL,reserved_at=NULL,authorized_at=NULL,settled_at=NULL,paid=false,
			ready_at=statement_timestamp(),staging_purge_at=NULL,staging_purge_if_refused_at=NULL,
			metadata=(COALESCE(c.metadata,'{}'::jsonb)-'failure_reason'-'vendor_resend'-'vendor_job'
					-CASE WHEN c.route='gpu' THEN 'vendor_spans' ELSE '' END)
				||CASE WHEN c.route='gpu' THEN '{}'::jsonb ELSE '{"reuploaded":true}'::jsonb END
				||CASE WHEN c.route='gpu' OR `+handedOver+` THEN jsonb_build_object('gpu_handover',
					jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s))) ELSE '{}'::jsonb END
		FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND `+reopenable+`
		RETURNING c.uid,c.session_id
	)
	UPDATE sessions s SET last_chunk_at=clock_timestamp(),empty_at=NULL,
		initialize_started_at=CASE WHEN s.empty_at IS NULL THEN s.initialize_started_at END
	FROM reopened r WHERE s.uid=r.uid AND s.session_id=r.session_id`, c.UID, c.Key, c.Object.URI, c.Object.Generation)
	return tag.RowsAffected() == 1, err
}
