package sessionstore

import (
	"context"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Recovery only updates existing rows. A normal admission could create a
// new session or reserve new minutes if any part of the manifest disappeared.
type retryPart struct {
	Key                           session.IdempotencyKey
	Session, Conversation, Target string
	Flushed                       int64
	Start, End                    float64
	Failed                        bool
	Generation                    int64
}

const retrySQL = `SELECT c.chunk_key,COALESCE(c.session_id,''),COALESCE(s.conversation_id,''),
 COALESCE(s.target_conversation_id,''),COALESCE(s.flushed,0),c.capture_start_s,c.capture_end_s,
 c.state='failed',COALESCE(c.object_generation,0)
 FROM session_external_receipts r JOIN session_chunks c ON c.uid=r.uid AND c.chunk_key=ANY(r.keys)
 LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
 WHERE r.uid=$1 AND r.content_id=$2 AND r.epoch=$3 AND r.handle=$4 AND r.committed
 AND r.handle=ANY(c.upload_ids) AND r.keys=$5::text[] AND c.kind='external_upload'
 AND NOT EXISTS (SELECT FROM session_engine_seals WHERE uid=r.uid AND sealed_through>=r.epoch)
 AND NOT EXISTS (SELECT FROM session_owner_privacy WHERE uid=r.uid AND (refused OR deleting OR purge_staging))
 AND (s.session_id IS NOT NULL AND s.journal_generation IS NULL
 AND s.kind='external_upload' AND s.closed_at IS NULL AND NOT s.live AND COALESCE(s.target_conversation_id,'')=''
 AND s.revision=s.flushed AND NOT EXISTS (
 SELECT FROM session_chunks d WHERE d.uid=c.uid AND d.session_id=s.session_id AND
 (COALESCE(d.metadata->>'device_target','')<>'' OR d.metadata ? 'device_unsaved_since'
 OR COALESCE(d.metadata->>'conversation_id','')<>''
 OR (s.conversation_id IS NULL AND COALESCE(d.metadata->>'client_device_id','')<>'')))
 AND ` + visibleSession + `
 AND (c.state='complete' OR (` + reopenable + ` AND c.result IS NULL AND c.allowance_deadline IS NULL
 AND NOT c.paid AND c.speech_seconds=0 AND c.attempts>0 AND c.authorized_at IS NULL
 AND NOT ` + byokChunk + ` AND NOT c.metadata ?| ARRAY['free_settled','journal_content','hold_content','journal_generation']
 AND c.object_generation IS NOT NULL AND c.staging_purge_at IS NULL AND NOT ` + handedOver + `
 AND c.metadata->>'engine_epoch'=$3::bigint::text AND c.metadata->>'privacy_generation'=$6::bigint::text
 AND COALESCE(c.metadata->>'conversation_id','')=$7)))
 ORDER BY c.chunk_key FOR UPDATE OF c,r`

// RetryMissing reuses the signed-in owner's committed receipt under the
// outer content and deletion fences. Verify the same manifest either side
// of object I/O. No database row locks are held during the upload.
func (s *Store) RetryMissing(ctx context.Context, a queue.Admitting, content, handle, target string, epoch, privacy int64,
	keys []session.IdempotencyKey, check func(queue.Admitting, session.Session) error, stage func(queue.Admitting, session.IdempotencyKey) (session.ObjectRef, error)) error {
	if err := a.Err(); err != nil {
		return err
	}
	if len(keys) == 0 || len(keys) > 128 || session.UploadHandle(keys) != handle {
		return session.ErrStagedKey
	}
	keys = slices.Compact(slices.Sorted(slices.Values(keys)))
	uid := a.Tenant()
	var expected []retryPart
	refs := make(map[session.IdempotencyKey]session.ObjectRef)
	var binding session.Session
	read := func(tx pgx.Tx) error {
		parts, err := s.retryManifest(ctx, tx, uid, content, handle, target, epoch, privacy, keys)
		if err != nil {
			return err
		}
		if expected != nil {
			if !slices.Equal(parts, expected) {
				return session.ErrStagedKey
			}
			return commitRetry(ctx, tx, uid, parts, refs)
		}
		expected = parts
		first := parts[0]
		binding = session.Session{ID: first.Session, ConversationID: first.Conversation, Flushed: first.Flushed}
		return nil
	}
	if err := pg.InTx(ctx, s.pool, read); err != nil {
		return err
	}
	if err := check(a, binding); err != nil {
		return err
	}
	if err := stageMissing(a, expected, refs, stage); err != nil {
		return err
	}
	if err := check(a, binding); err != nil {
		return err
	}
	if err := a.Err(); err != nil {
		return err
	}
	return pg.InTx(ctx, s.pool, read)
}

func checkRetrySpans(ctx context.Context, tx pgx.Tx, uid string, parts []retryPart, keys []session.IdempotencyKey) error {
	spans := make([]pg.SessionCapture, 0, len(parts))
	for i, p := range parts {
		// A purge can cancel the receipt but leave another session visible to polls.
		if p.Session == "" || p.Session != parts[0].Session || p.Key != keys[i] {
			return session.ErrStagedKey
		}
		spans = append(spans, pg.SessionCapture{Start: p.Start, End: p.End, ChunkKey: string(p.Key), Target: p.Target})
	}
	blocked, err := pg.SessionCaptureBlocked(ctx, tx, uid, spans, session.CaptureGap.Seconds())
	if err != nil {
		return err
	}
	if blocked {
		return queue.ErrErased
	}
	return nil
}

func commitRetry(ctx context.Context, tx pgx.Tx, uid string, parts []retryPart, refs map[session.IdempotencyKey]session.ObjectRef) error {
	for _, p := range parts {
		if !p.Failed {
			continue
		}
		c := session.Chunk{UID: uid, Key: p.Key, Object: refs[p.Key]}
		ok, err := reopen(ctx, tx, c)
		if err != nil {
			return err
		}
		if !ok {
			return session.ErrStagedKey
		}
		if _, err = tx.Exec(ctx, `UPDATE session_chunks SET metadata=metadata||'{"phone_retry":true}'::jsonb WHERE uid=$1 AND chunk_key=$2`, uid, p.Key); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) retryManifest(ctx context.Context, tx pgx.Tx, uid, content, handle, target string, epoch, privacy int64, keys []session.IdempotencyKey) ([]retryPart, error) {
	if err := s.lockAdmission(ctx, tx, uid); err != nil {
		return nil, err
	}
	rows, err := tx.Query(ctx, retrySQL, uid, content, epoch, handle, keys, privacy, target)
	if err != nil {
		return nil, err
	}
	parts, err := pgx.CollectRows(rows, pgx.RowToStructByPos[retryPart])
	if err != nil {
		return nil, err
	}
	// Purged parts are gone for good. Repair the ones that are left.
	kept, err := replayKeys(ctx, tx, uid, handle, session.UploadDetails{ContentID: content, EngineEpoch: epoch})
	if err != nil {
		return nil, err
	}
	if kept != nil {
		slices.Sort(kept)
		keys = kept
	}
	if len(parts) != len(keys) {
		// A manifest may be ineligible for ordinary reasons such as a
		// refunded reservation. Do not report a privacy decision here.
		return nil, session.ErrStagedKey
	}
	if err := checkRetrySpans(ctx, tx, uid, parts, keys); err != nil {
		return nil, err
	}
	return parts, nil
}

func stageMissing(a queue.Admitting, expected []retryPart, refs map[session.IdempotencyKey]session.ObjectRef, stage func(queue.Admitting, session.IdempotencyKey) (session.ObjectRef, error)) error {
	for _, p := range expected {
		if !p.Failed {
			continue
		}
		ref, err := stage(a, p.Key)
		if err != nil {
			return err
		}
		if ref.URI == "" || ref.Generation <= 0 || ref.Generation == p.Generation {
			return session.ErrChunkObject
		}
		refs[p.Key] = ref
	}
	if len(refs) == 0 {
		return session.ErrAbsent
	}
	return nil
}
