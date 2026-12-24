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
	// ContentID names the upload, so that a retry finds its own receipt.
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
//
// A retry whose receipt exists is offered only that receipt's own chunks. Its
// manifest is fixed, so any other cut would conflict with it on every retry and
// its failed audio would never be transcribed. They passed the scope when it was
// written, and a merge or a privacy change since does not alter what it holds,
// so neither is asked again and no conversation is named for the edge to check.
func (s *Store) RepeatCandidates(ctx context.Context, a queue.Admitting, q RepeatQuery) ([]RepeatChunk, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, `WITH own AS (SELECT keys FROM session_external_receipts
		WHERE uid=$1 AND content_id=$9 AND epoch=$2::bigint)
		SELECT c.chunk_key,c.capture_start_s,c.capture_end_s,c.object_uri||'#'||c.object_generation,c.session_id,
		CASE WHEN EXISTS (SELECT FROM own) THEN '' ELSE COALESCE(s.conversation_id,'') END
		FROM sessions s JOIN session_chunks c ON c.uid=s.uid AND c.session_id=s.session_id
		WHERE s.uid=$1 AND s.capture_start_s<$4 AND s.capture_end_s>$3
		AND c.capture_start_s<$4 AND c.capture_start_s>$3-7200 AND c.capture_end_s>$3 AND `+repeatHeld+`
		AND CASE WHEN EXISTS (SELECT FROM own) THEN EXISTS (SELECT FROM own WHERE c.chunk_key=ANY(own.keys)) ELSE
		c.metadata->>'source'=$5 AND c.metadata->>'client_device_id'=$6
		AND c.metadata->'is_locked'=to_jsonb($7::boolean) AND c.metadata->>'privacy_generation'=$8::bigint::text
		AND c.metadata->>'conversation_id'='' AND c.metadata->'untrusted_capture'='false'::jsonb END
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
