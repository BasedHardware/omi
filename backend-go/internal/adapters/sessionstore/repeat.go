package sessionstore

import (
	"context"
	"errors"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A phone that regroups its files resends audio Go already holds (SCA-10803).
// The edge compares samples with the chunks listed by RepeatCandidates, keeps
// only what is not identical, and names the matched chunks as the upload's
// covered keys. Nothing new is stored: the receipt follows those chunks.

// repeatHeld is a chunk Go has already transcribed: an ordinary upload of this
// epoch, complete, in a session the owner can still see. Audio still being
// transcribed is never covered: if it failed later, a retry would arrive whole
// and conflict with the receipt that covered it. Anything else is sent again.
const repeatHeld = `c.kind='external_upload' AND c.state='complete'
	AND c.object_uri IS NOT NULL AND NOT c.metadata ? 'phone_retry' AND NOT c.metadata ? 'journal_generation'
	AND c.metadata->>'engine_epoch'=$2::bigint::text AND ` + visibleSession

// RepeatQuery is one decoded unit's capture and the scope its audio must share.
type RepeatQuery struct {
	Epoch, Generation int64
	Source, Device    string
	Locked            bool
	Start, End        float64
}

// RepeatChunk is a held chunk an upload may repeat.
type RepeatChunk struct {
	Key          session.IdempotencyKey `json:"key"`
	Start        float64                `json:"capture_start"`
	End          float64                `json:"capture_end"`
	Audio        string                 `json:"audio_uri"`
	Session      string                 `json:"session"`
	Conversation string                 `json:"conversation_id"`
}

const maxRepeatCandidates = 16

// RepeatReceipt is the fixed list of pieces an earlier attempt of the same
// content recorded.
type RepeatReceipt struct {
	Committed bool          `json:"committed"`
	Chunks    []RepeatPiece `json:"chunks"`
}

// RepeatPiece is one key of a receipt. A piece whose row is gone was purged. It
// has no capture and counts as complete, and the edge must not send it again:
// the receipt outlives it when another upload brought the piece, but its audio
// is still refused.
type RepeatPiece struct {
	Key      session.IdempotencyKey `json:"key"`
	Start    *float64               `json:"capture_start"`
	End      *float64               `json:"capture_end"`
	Complete bool                   `json:"complete"`
}

// RepeatReceipt returns the upload's own receipt, or nil before its first
// attempt. The receipt's list cannot change, so the edge must cut a retry by it:
// any other cut conflicts on every retry and its failed audio is never
// transcribed. The rows are listed in any state, because the keys alone prove
// which samples the edge may send or leave out.
func (s *Store) RepeatReceipt(ctx context.Context, a queue.Admitting, content string, epoch int64) (*RepeatReceipt, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, `SELECT r.committed,k.key,c.capture_start_s,c.capture_end_s,
		COALESCE(c.state IN ('complete','silent'),true)
		FROM session_external_receipts r CROSS JOIN unnest(r.keys) k(key)
		LEFT JOIN session_chunks c ON c.uid=r.uid AND c.chunk_key=k.key
		WHERE r.uid=$1 AND r.content_id=$2 AND r.epoch=$3 ORDER BY k.key`, a.Tenant(), content, epoch)
	if err != nil {
		return nil, err
	}
	var receipt RepeatReceipt
	receipt.Chunks, err = pgx.CollectRows(rows, func(row pgx.CollectableRow) (RepeatPiece, error) {
		var piece RepeatPiece
		return piece, row.Scan(&receipt.Committed, &piece.Key, &piece.Start, &piece.End, &piece.Complete)
	})
	if err != nil || len(receipt.Chunks) == 0 {
		return nil, err
	}
	return &receipt, nil
}

// RepeatCandidates lists held chunks of the same owner, device, source, lock
// and privacy generation whose capture meets the query's. Only unbound uploads
// with a trusted clock qualify, on both sides. Overlap in time is never proof
// here: the edge compares the audio itself.
func (s *Store) RepeatCandidates(ctx context.Context, a queue.Admitting, q RepeatQuery) ([]RepeatChunk, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, `SELECT c.chunk_key,c.capture_start_s,c.capture_end_s,
		c.object_uri||'#'||c.object_generation,c.session_id,COALESCE(s.conversation_id,'')
		FROM sessions s JOIN session_chunks c ON c.uid=s.uid AND c.session_id=s.session_id
		WHERE s.uid=$1 AND s.capture_start_s<$4 AND s.capture_end_s>$3
		AND c.capture_start_s<$4 AND c.capture_start_s>$3-7200 AND c.capture_end_s>$3 AND `+repeatHeld+`
		AND c.metadata->>'source'=$5 AND c.metadata->>'client_device_id'=$6
		AND c.metadata->'is_locked'=to_jsonb($7::boolean) AND c.metadata->>'privacy_generation'=$8::bigint::text
		AND c.metadata->>'conversation_id'='' AND c.metadata->'untrusted_capture'='false'::jsonb
		ORDER BY c.capture_start_s,c.chunk_key LIMIT $9`,
		a.Tenant(), q.Epoch, q.Start, q.End, q.Source, q.Device, q.Locked, q.Generation, maxRepeatCandidates)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[RepeatChunk])
}

// heldRepeats loads the upload's covered chunks at commit. One that is no longer
// held refuses the whole admission, so the edge sends the audio again instead of
// a receipt that follows nothing. It takes no row lock: the caller holds the
// owner's privacy lock, so no purge can run, and nothing else takes a complete
// chunk back. Locking chunks before their session could deadlock with settlement.
//
// The upload's own pieces must be new too. One that an earlier upload already
// has would keep that upload's result, which can be silent, failed or blocked,
// and inside the whole unit it would have been transcribed.
func heldRepeats(ctx context.Context, tx pgx.Tx, uid string, details session.UploadDetails) ([]session.Chunk, error) {
	covered := slices.Compact(slices.Sorted(slices.Values(details.Covered)))
	if len(covered) == 0 {
		return nil, nil
	}
	rows, err := tx.Query(ctx, "SELECT "+chunkColumns+` FROM session_chunks c
		JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
		WHERE c.uid=$1 AND c.chunk_key=ANY($3::text[]) AND `+repeatHeld+`
		ORDER BY c.chunk_key`, uid, details.EngineEpoch, covered)
	if err != nil {
		return nil, err
	}
	held, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (session.Chunk, error) {
		var c session.Chunk
		return c, row.Scan(chunkFields(&c)...)
	})
	if err != nil {
		return nil, err
	}
	var known bool
	if err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=ANY($2::text[])
		AND chunk_key<>ALL($3::text[]))`, uid, details.Keys, covered).Scan(&known); err != nil {
		return nil, err
	}
	if known || len(held) != len(covered) {
		return nil, session.ErrCoveredChanged
	}
	return held, nil
}

// withRepeats adds the covered chunks to a retry of a committed upload, so the
// retry reads as the same receipt. They were held when the upload committed.
// Every piece of a committed upload had a row, so a sent one without a row was
// purged. Refuse it: a closed recording's time fence misses audio under half a
// second.
func withRepeats(ctx context.Context, tx pgx.Tx, uid string, chunks []session.Chunk, covered []session.IdempotencyKey) ([]session.Chunk, error) {
	for _, sent := range chunks {
		if _, err := lookup(ctx, tx, uid, sent.Key); errors.Is(err, session.ErrAbsent) {
			return nil, session.ErrDeleted
		} else if err != nil {
			return nil, err
		}
	}
	for _, key := range slices.Compact(slices.Sorted(slices.Values(covered))) {
		c, err := lookup(ctx, tx, uid, key)
		switch {
		case err == nil:
			chunks = append(chunks, c)
		case !errors.Is(err, session.ErrAbsent):
			return nil, err
		}
	}
	return chunks, nil
}

// attachUpload adds the upload to the chunks an earlier one admitted.
func attachUpload(ctx context.Context, tx pgx.Tx, uid, handle string, keys []string, details session.UploadDetails) error {
	if len(keys) == 0 {
		return nil
	}
	_, err := tx.Exec(ctx, `WITH mine AS (SELECT chunk_key FROM session_chunks
  WHERE uid=$1 AND chunk_key=ANY($2) AND NOT upload_ids @> ARRAY[$3::text] ORDER BY chunk_key FOR NO KEY UPDATE)
 UPDATE session_chunks c SET upload_ids=array_append(upload_ids,$3),
 upload_details=upload_details||jsonb_build_object($3::text,jsonb_build_array($4::int,$5::text))
 FROM mine WHERE c.uid=$1 AND c.chunk_key=mine.chunk_key`, uid, keys, handle, details.Files, details.Lane)
	return err
}

// priorChunks runs under the tenant lock. A publication can hold a closed
// session while it waits for its successor. Lock failed repeats before a new
// chunk can bind to that successor, regardless of their order in the upload.
func (s *Store) priorChunks(ctx context.Context, tx pgx.Tx, uid string, chunks []session.Chunk, kind session.Kind) (map[session.IdempotencyKey]session.Chunk, []int, error) {
	prior := make(map[session.IdempotencyKey]session.Chunk)
	var failures []session.IdempotencyKey
	var retries []int
	for i, c := range chunks {
		row, err := lookup(ctx, tx, uid, c.Key)
		if errors.Is(err, session.ErrAbsent) {
			continue
		}
		if err != nil {
			return nil, nil, err
		}
		if row.Kind != kind {
			return nil, nil, session.ErrChunkKind
		}
		prior[c.Key] = row
		if s.SecondTranscriber && kind == session.ExternalUpload && row.State == session.Failed && c.State == session.Pending {
			failures = append(failures, row.Key)
			retries = append(retries, i)
		}
	}
	if len(failures) != 0 {
		if err := lockSessionsOf(ctx, tx, uid, failures); err != nil {
			return nil, nil, err
		}
	}
	return prior, retries, nil
}

// A fresh neighbour should see an eligible empty session, but returning a
// reservation can lock completed chunks across the month. Bind every fresh
// chunk before the first refund.
func (s *Store) bindUpload(ctx context.Context, tx pgx.Tx, uid, handle string, chunks []session.Chunk, details session.UploadDetails, out *admittedUpload) ([]bool, []string, error) {
	prior, retries, err := s.priorChunks(ctx, tx, uid, chunks, details.Kind)
	if err != nil {
		return nil, nil, err
	}
	for _, i := range retries {
		if _, err = tx.Exec(ctx, prepareEmptySQL, uid, chunks[i].Key, chunks[i].Metadata); err != nil {
			return nil, nil, err
		}
	}
	out.chunks = make([]session.Chunk, len(chunks))
	fresh := make([]bool, len(chunks))
	var repeated []string
	for i, c := range chunks {
		row, exists := prior[c.Key]
		if exists {
			repeated = append(repeated, string(row.Key))
		} else {
			row, err = s.admitChunk(ctx, tx, handle, c, details)
			if err != nil {
				return nil, nil, err
			}
			prior[c.Key] = row
			fresh[i] = true
		}
		out.chunks[i] = row
	}
	for _, i := range retries {
		out.chunks[i], fresh[i], err = s.reopenExpired(ctx, tx, out.chunks[i], chunks[i])
		if err != nil {
			return nil, nil, err
		}
	}
	return fresh, repeated, nil
}
