package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Staged units carry object references and the metadata needed to recheck privacy.
type stagedChunk struct {
	UID              string                 `json:"uid"`
	Key              session.IdempotencyKey `json:"key"`
	CaptureStart     float64                `json:"capture_start"`
	CaptureEnd       float64                `json:"capture_end"`
	State            session.State          `json:"state"`
	Route            session.Route          `json:"route"`
	Metadata         json.RawMessage        `json:"metadata"`
	ObjectURI        string                 `json:"object_uri"`
	ObjectGeneration int64                  `json:"object_generation"`
}

func completeExternalManifest(ctx context.Context, tx pgx.Tx, uid, handle string, chunks []session.Chunk, details session.UploadDetails) ([]session.Chunk, error) {
	details.Keys = slices.Compact(slices.Sorted(slices.Values(details.Keys)))
	if err := registerReceipt(ctx, tx, uid, handle, details); err != nil {
		return nil, err
	}
	var committed, cancelled bool
	if err := tx.QueryRow(ctx, `SELECT committed,cancelled FROM session_external_receipts
		WHERE uid=$1 AND content_id=$2 AND epoch=$3`, uid, details.ContentID, details.EngineEpoch).Scan(&committed, &cancelled); err != nil {
		return nil, err
	}
	if cancelled {
		return survivingReplay(ctx, tx, uid, handle, chunks, details)
	}
	if committed {
		return withRepeats(ctx, tx, uid, chunks, details.Covered)
	}
	for _, c := range chunks {
		if !slices.Contains(details.Keys, c.Key) || slices.Contains(details.Covered, c.Key) {
			return nil, session.ErrStagedKey
		}
		payload, err := json.Marshal(stagedChunk{
			UID: uid, Key: c.Key, CaptureStart: c.CaptureStart, CaptureEnd: c.CaptureEnd,
			State: c.State, Route: c.Route, Metadata: c.Metadata, ObjectURI: c.Object.URI, ObjectGeneration: c.Object.Generation,
		})
		if err != nil {
			return nil, err
		}
		if _, err := tx.Exec(ctx, `INSERT INTO session_external_parts (uid,content_id,epoch,chunk_key,payload)
			VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING`, uid, details.ContentID, details.EngineEpoch, c.Key, payload); err != nil {
			return nil, err
		}
	}
	all, err := stagedManifest(ctx, tx, uid, details.ContentID, details.EngineEpoch)
	if err != nil || len(all)+len(details.Covered) < len(details.Keys) {
		return nil, err // durable staging, still no session custody
	}
	if err := validateManifestFences(ctx, tx, uid, all); err != nil {
		return nil, err
	}
	held, heldErr := heldRepeats(ctx, tx, uid, details)
	if heldErr != nil {
		return nil, heldErr
	}
	all = append(all, held...)
	if _, err := tx.Exec(ctx, `UPDATE session_external_receipts SET committed=true
		WHERE uid=$1 AND content_id=$2 AND epoch=$3`, uid, details.ContentID, details.EngineEpoch); err != nil {
		return nil, err
	}
	if _, err := tx.Exec(ctx, `DELETE FROM session_external_parts
		WHERE uid=$1 AND content_id=$2 AND epoch=$3`, uid, details.ContentID, details.EngineEpoch); err != nil {
		return nil, err
	}
	return all, nil
}

func stagedManifest(ctx context.Context, tx pgx.Tx, uid, contentID string, epoch int64) ([]session.Chunk, error) {
	rows, err := tx.Query(ctx, `SELECT payload FROM session_external_parts
		WHERE uid=$1 AND content_id=$2 AND epoch=$3 ORDER BY
		(payload->>'capture_start')::double precision,chunk_key`, uid, contentID, epoch)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (session.Chunk, error) {
		var chunk stagedChunk
		err := row.Scan(&chunk)
		return session.Chunk{
			UID: chunk.UID, Key: chunk.Key, CaptureStart: chunk.CaptureStart, CaptureEnd: chunk.CaptureEnd,
			State: chunk.State, Route: chunk.Route, Metadata: chunk.Metadata,
			Object: session.ObjectRef{URI: chunk.ObjectURI, Generation: chunk.ObjectGeneration},
		}, err
	})
}

func validateManifestFences(ctx context.Context, tx pgx.Tx, uid string, all []session.Chunk) error {
	var locked bool
	if lockErr := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid).Scan(&locked); lockErr != nil {
		return lockErr
	}
	if !locked {
		return queue.ErrState
	}
	spans := make([]pg.SessionCapture, 0, len(all))
	for _, c := range all {
		var meta session.Metadata
		if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
			return session.ErrStagedMetadata
		}
		span := pg.SessionCapture{Start: c.CaptureStart, End: c.CaptureEnd}
		if !meta.UntrustedCapture {
			span.Target = meta.ConversationID
		}
		spans = append(spans, span)
	}
	return refuseBlocked(ctx, tx, uid, spans)
}

func refuseBlocked(ctx context.Context, tx pgx.Tx, uid string, spans []pg.SessionCapture) error {
	blocked, err := pg.SessionCaptureBlocked(ctx, tx, uid, spans, session.CaptureGap.Seconds())
	if err != nil || !blocked {
		return err
	}
	owner, final, err := pg.SessionCaptureRefusal(ctx, tx, uid, spans, session.CaptureGap.Seconds())
	if err != nil {
		return err
	}
	return session.PrivacyRefusal(owner, final)
}

// ReplayKeys narrows an exact, committed multipart replay before staging
// audio or checking capture spans. Nil leaves ordinary intake unchanged.
func (s *Store) ReplayKeys(ctx context.Context, a queue.Admitting, details session.UploadDetails) ([]session.IdempotencyKey, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	return replayKeys(ctx, s.pool, a.Tenant(), session.UploadHandle(details.Keys), details)
}

func replayKeys(ctx context.Context, db database, uid, handle string, details session.UploadDetails) ([]session.IdempotencyKey, error) {
	var keys []session.IdempotencyKey
	err := db.QueryRow(ctx, `SELECT ARRAY(
   SELECT c.chunk_key FROM session_chunks c JOIN sessions s USING(uid,session_id)
   WHERE c.uid=r.uid AND c.chunk_key=ANY(r.keys) AND r.handle=ANY(c.upload_ids) AND NOT `+deletedBinding+`)
   FROM session_external_receipts r WHERE r.uid=$1 AND r.content_id=$2 AND r.epoch=$3 AND r.handle=$4
   AND r.committed AND (r.cancelled OR EXISTS (
    SELECT FROM session_chunks c JOIN sessions s USING(uid,session_id)
    WHERE c.uid=r.uid AND c.chunk_key=ANY(r.keys) AND `+deletedBinding+`))`,
		uid, details.ContentID, details.EngineEpoch, handle).Scan(&keys)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err == nil && len(keys) == 0 {
		return nil, session.ErrDeleted
	}
	return keys, err
}

// Purging one part cancels handback of the bundle. A repeat can only
// reopen surviving rows of the committed manifest, never insert a purged key.
func survivingReplay(ctx context.Context, tx pgx.Tx, uid, handle string, chunks []session.Chunk, details session.UploadDetails) ([]session.Chunk, error) {
	keys, err := replayKeys(ctx, tx, uid, handle, details)
	if err != nil {
		return nil, err
	}
	for _, c := range chunks {
		if !slices.Contains(keys, c.Key) {
			return nil, session.ErrDeleted
		}
	}
	return chunks, nil
}
