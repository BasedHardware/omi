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

// repeatHeld is a chunk whose audio Go still holds and will transcribe, or has:
// an ordinary upload of this epoch, not failed, in a session nobody deleted or
// is purging. Anything else is no proof, and its audio is sent again.
const repeatHeld = `c.kind='external_upload' AND c.state IN ('pending','reserved','complete')
	AND c.object_uri IS NOT NULL AND NOT c.metadata ? 'phone_retry' AND NOT c.metadata ? 'journal_generation'
	AND c.metadata->>'engine_epoch'=$2::bigint::text AND s.deleted_at IS NULL
	AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid
		AND p.conversation_id IN (c.session_id, s.conversation_id))`

// RepeatQuery is one decoded unit's capture and the scope its audio must share.
type RepeatQuery struct {
	Epoch, Generation int64
	Source, Device    string
	Locked            bool
	Start, End        float64
	// ContentID excludes the chunks of this upload's own earlier attempt.
	ContentID string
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
		AND NOT c.upload_ids && ARRAY(SELECT handle FROM session_external_receipts WHERE uid=$1 AND content_id=$9)
		ORDER BY c.capture_start_s,c.chunk_key LIMIT $10`,
		a.Tenant(), q.Epoch, q.Start, q.End, q.Source, q.Device, q.Locked, q.Generation, q.ContentID, maxRepeatCandidates)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[RepeatChunk])
}

// heldRepeats loads the upload's covered chunks at commit and locks them. One
// that is no longer held refuses the whole admission, so the edge sends the
// audio again instead of a receipt that follows nothing.
func heldRepeats(ctx context.Context, tx pgx.Tx, uid string, details session.UploadDetails) ([]session.Chunk, error) {
	covered := slices.Compact(slices.Sorted(slices.Values(details.Covered)))
	if len(covered) == 0 {
		return nil, nil
	}
	rows, err := tx.Query(ctx, "SELECT "+chunkColumns+` FROM session_chunks c
		JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
		WHERE c.uid=$1 AND c.chunk_key=ANY($3::text[]) AND `+repeatHeld+`
		ORDER BY c.chunk_key FOR NO KEY UPDATE OF c`, uid, details.EngineEpoch, covered)
	if err != nil {
		return nil, err
	}
	held, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (session.Chunk, error) {
		var c session.Chunk
		return c, row.Scan(chunkFields(&c)...)
	})
	if err == nil && len(held) != len(covered) {
		err = session.ErrCoveredChanged
	}
	return held, err
}

// withRepeats adds the covered chunks to a retry of a committed upload, so the
// retry reads as the same receipt. They were held when the upload committed.
func withRepeats(ctx context.Context, tx pgx.Tx, uid string, chunks []session.Chunk, covered []session.IdempotencyKey) ([]session.Chunk, error) {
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
