package sessionstore

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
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
	var charged string
	var seconds float64
	var sid string
	uid := a.Tenant()
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// A mixed upload can bind a new part before updating this repeat.
		// Share its admission barrier before taking the part, so neither waits
		// for the other with the recording session already locked.
		if moved == nil {
			if _, err := tx.Exec(ctx, `SELECT FROM queue_tenants t JOIN session_chunks c ON c.uid=t.uid
    WHERE c.uid=$1 AND c.chunk_key=$2 AND c.kind='native_record' FOR SHARE OF t`, uid, key); err != nil {
				return err
			}
		}
		err := tx.QueryRow(ctx, `UPDATE session_chunks c SET
		state=CASE WHEN $6::jsonb IS NULL THEN 'complete' ELSE 'pending' END,
		route=CASE WHEN $6::jsonb IS NULL THEN c.route ELSE 'modulate' END,
		settled_at=CASE WHEN $6::jsonb IS NULL THEN statement_timestamp() END,
		reservation=CASE WHEN $6::jsonb IS NULL THEN c.reservation END,
		reserved_at=CASE WHEN $6::jsonb IS NULL THEN c.reserved_at END,
		authorized_at=CASE WHEN $6::jsonb IS NULL THEN c.authorized_at END,
		attempts=CASE WHEN $6::jsonb IS NULL THEN c.attempts ELSE 0 END,
		lease_until=NULL,ready_at=statement_timestamp(),
		staging_purge_at=CASE WHEN $6::jsonb IS NULL AND `+keepNoAudio+` THEN statement_timestamp() ELSE c.staging_purge_at END,
		metadata=CASE WHEN $6::jsonb IS NULL AND c.kind='native_record' AND c.object_generation>0
                THEN COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('gpu_terminal_empty_generation',c.object_generation)
            WHEN $6::jsonb IS NULL THEN c.metadata
			ELSE (COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',$6::jsonb) END
		FROM sessions s
		WHERE c.route='gpu' AND ($5 OR c.attempts >= $4) AND `+liveComputeReservation+` AND `+visibleSession+`
		RETURNING CASE WHEN c.kind='external_upload' THEN c.upload_ids END,c.capture_end_s-c.capture_start_s,COALESCE(c.metadata->>'free_period',''),CASE WHEN c.kind='native_record' THEN c.session_id ELSE '' END`,
			uid, key, token, maxAttempts, terminal, moved).Scan(&handles, &seconds, &charged, &sid)
		if err != nil || moved != nil || sid == "" {
			return err
		}
		_, err = keepRecording(ctx, tx, uid, sid)
		return err
	})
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
	if charged != "" {
		s.releaseSettled(ctx, a, charged)
	}
	s.observeHandoverTo("no_speech")
	s.observeAudio(AudioEvent{Kind: "completed", Outcome: "silence", Seconds: seconds})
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
	var seconds float64
	err := s.pool.QueryRow(ctx, `UPDATE session_chunks c SET state='pending',route='soniox',attempts=0,reservation=NULL,reserved_at=NULL,
			lease_until=NULL,authorized_at=NULL,ready_at=statement_timestamp()
		FROM sessions s
		WHERE c.route='modulate' AND c.authorized_at IS NOT NULL AND `+handedOver+` AND `+liveComputeReservation+` AND `+visibleSession+`
		RETURNING c.capture_end_s-c.capture_start_s`, a.Tenant(), key, token).Scan(&seconds)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	s.observeHandoverTo("soniox")
	// Modulate answered with no words: a paid attempt, ended empty.
	s.observeAudio(AudioEvent{Vendor: string(session.Modulate), VendorOutcome: "empty_validated", Seconds: seconds})
	return true, nil
}

// gpuFailed is a chunk whose GPU failure left nothing transcribed. Only
// FailGPU leaves a failed GPU row unsettled: cancellation, erasure, deletion,
// privacy refusal, engine seals and allowance or lease expiry all stamp
// settled_at.
const gpuFailed = `(c.state='failed' AND c.route='gpu' AND c.settled_at IS NULL)`

const reopenScope = `c.kind='external_upload' AND s.uid=c.uid AND s.session_id=c.session_id AND ` + visibleSession

const reopenable = `(` + gpuFailed + ` OR ` + expiredHold + `) AND ` + reopenScope

// Reopenable reports whether a new upload of this chunk's audio may reopen it,
// so intake knows to stage that audio again, and whether that copy must be new.
func (s *Store) Reopenable(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) (reopen, replace bool, err error) {
	if err = a.Err(); err != nil || !s.SecondTranscriber {
		return false, false, err
	}
	if err = s.checkedReopenable(ctx, a, key); err == nil {
		err = s.pool.QueryRow(ctx, replaceCopySQL, a.Tenant(), key).Scan(&replace)
	}
	if errors.Is(err, pgx.ErrNoRows) || errors.Is(err, session.ErrDeleted) {
		return false, false, nil
	}
	return err == nil, replace, err
}

func (s *Store) checkedReopenable(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) error {
	var generation *int64
	err := s.pool.QueryRow(ctx, `SELECT s.journal_generation FROM session_chunks c,sessions s
		WHERE c.uid=$1 AND c.chunk_key=$2 AND `+reopenable, a.Tenant(), key).Scan(&generation)
	if err != nil {
		return err
	}
	if generation != nil {
		return session.ErrInvalid
	}
	return nil
}

// ReopenableUpload reports whether any chunk of an upload may be reopened. Its
// receipt is then withheld, so the phone's retry reaches admission.
func (s *Store) ReopenableUpload(ctx context.Context, a queue.Admitting, handle string) (bool, error) {
	if err := a.Err(); err != nil || !s.SecondTranscriber {
		return false, err
	}
	rows, err := s.pool.Query(ctx, `WITH c AS MATERIALIZED (SELECT uid,session_id,chunk_key,state,route,kind,settled_at,
			allowance_deadline,authorized_at,result,object_uri,staging_purge_at,staging_purge_if_refused_at,metadata FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])
		SELECT c.chunk_key FROM c,sessions s WHERE c.uid=$1 AND `+reopenable, a.Tenant(), handle)
	if err != nil {
		return false, err
	}
	keys, err := pgx.CollectRows(rows, pgx.RowTo[session.IdempotencyKey])
	if err != nil {
		return false, err
	}
	for _, key := range keys {
		if ok, _, err := s.Reopenable(ctx, a, key); ok || err != nil {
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
		if err = retake(ctx, tx, row.UID, string(row.Key)); err != nil {
			return err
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
	tag, err := tx.Exec(ctx, `WITH reopened AS (
		UPDATE session_chunks c SET state='pending',route='modulate',object_uri=$3,object_generation=$4,
			attempts=0,authorized_at=NULL,ready_at=statement_timestamp(),staging_purge_at=NULL,staging_purge_if_refused_at=NULL,
			metadata=(COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',
				jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s)))
		FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND `+gpuFailed+` AND `+reopenScope+`
		RETURNING c.uid,c.session_id
	)
	UPDATE sessions s SET last_chunk_at=clock_timestamp(),empty_at=NULL,
		initialize_started_at=CASE WHEN s.empty_at IS NULL THEN s.initialize_started_at END
	FROM reopened r WHERE s.uid=r.uid AND s.session_id=r.session_id`, c.UID, c.Key, c.Object.URI, c.Object.Generation)
	return tag.RowsAffected() == 1, err
}
