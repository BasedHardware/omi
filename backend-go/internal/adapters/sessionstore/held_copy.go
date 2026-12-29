package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/recording/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A private-cloud recording has no age limit only with affirmative permission.
// Absence, a finite clock or an ambiguous policy never grants a longer life.
func unboundedAudio(user, row map[string]any) bool {
	if user["private_cloud_sync_enabled"] != true || row["private_cloud_sync_enabled"] != true ||
		user["migration_status"] != nil || row["deleted"] == true || row["discarded"] == true ||
		row["sync_merged_into"] != nil || session.RetainedCapture(row) {
		return false
	}
	if level := user["data_protection_level"]; level != "standard" && level != "enhanced" {
		return false
	}
	for _, data := range []map[string]any{user, row} {
		if data["kept_on_device"] == true || data["storage_off"] == true || data["retention_ambiguous"] == true ||
			data["retention_until"] != nil || data["expires_at"] != nil || data["audio_retention_days"] != nil ||
			data["audio_expires_at"] != nil {
			return false
		}
	}
	return true
}

func (s *Store) permitsHeld(ctx context.Context, a queue.Admitting, cid string) (bool, error) {
	var allowed bool
	err := s.NativeDocs.ReadTenant(ctx, a, func(read docstore.TenantReadTx) error {
		allowed = false
		var user, row map[string]any
		if ok, err := read.Get(nil, &user); err != nil || !ok {
			return err
		}
		if ok, err := read.Get([]string{"conversations", cid}, &row); err != nil || !ok || !unboundedAudio(user, row) {
			return err
		}
		if gone, err := read.Get([]string{docstore.ConversationTombstones, cid}, &struct{}{}); err != nil || gone {
			return err
		}
		var err error
		allowed, err = read.HoldClear()
		return err
	})
	return allowed, err
}

const heldSource = `SELECT c.object_uri,c.object_generation,COALESCE(s.conversation_id,NULLIF(s.target_conversation_id,''))
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 JOIN session_owner_privacy p ON p.uid=c.uid
 WHERE c.uid=$1 AND c.chunk_key=$2 AND c.state='pending' AND c.ready_at='infinity'
 AND c.allowance_deadline>statement_timestamp() AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL
 AND COALESCE(s.conversation_id,NULLIF(s.target_conversation_id,'')) IS NOT NULL
 AND s.deleted_at IS NULL AND s.empty_at IS NULL AND NOT p.refused AND NOT p.deleting AND NOT p.purge_staging
 AND p.generation::text=COALESCE(c.metadata->>'privacy_generation','0')
 AND c.audio_state IS NULL AND c.retention_ambiguous IS NOT TRUE
 AND COALESCE(c.metadata->>'kept_on_device','false')='false'
 AND COALESCE(c.metadata->>'storage_off','false')='false'
 AND NOT EXISTS(SELECT FROM session_privacy_purges x WHERE x.uid=c.uid AND
 (x.finished_at IS NULL OR x.conversation_id IN(s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))))
 AND NOT EXISTS(SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked AND
 r.conversation_id IN(s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))
 AND ` + recordPermission + `
 FOR UPDATE OF c SKIP LOCKED`

func (s *Store) preserveChunk(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, copier HeldCopier) (err error) {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	uid := a.Tenant()
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	var locked bool
	if err = tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid).Scan(&locked); err != nil || !locked {
		return err
	}
	var src session.ObjectRef
	var cid string
	err = tx.QueryRow(ctx, heldSource, uid, key).Scan(&src.URI, &src.Generation, &cid)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil
	}
	if err != nil {
		return err
	}
	if ok, e := s.permitsHeld(ctx, a, cid); e != nil || !ok {
		return e
	}
	dst, err := copier.CopyHeld(ctx, a, key, src)
	if err != nil {
		return err
	}
	// Keep ready_at=infinity. The existing allowance release owns that decision.
	// A crash before this write retries the same destination under the purge key.
	_, err = tx.Exec(ctx, `UPDATE session_chunks SET object_uri=$3,object_generation=$4,allowance_deadline=NULL,
 metadata=COALESCE(metadata,'{}')||'{"held_copy":true}'::jsonb WHERE uid=$1 AND chunk_key=$2`, uid, key, dst.URI, dst.Generation)
	if err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// HeldCursor belongs to a single worker loop. A refused or unavailable owner
// must not monopolize the oldest end of session_unfunded_expiry.
type HeldCursor struct {
	Deadline   time.Time
	Owner, Key string
}

type parkedPiece struct {
	deadline             time.Time
	owner, key, sid, cid string
	received             time.Time
}

// PreserveHeld checks one bounded page of parked chunks.
func (s *Store) PreserveHeld(ctx context.Context, after *HeldCursor, copier HeldCopier) error {
	rows, err := s.pool.Query(ctx, `SELECT c.allowance_deadline,c.uid,c.chunk_key,c.session_id,
 COALESCE(s.conversation_id,NULLIF(s.target_conversation_id,''),s.session_id),c.received_at
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.state='pending' AND c.allowance_deadline>now() AND c.ready_at='infinity' AND s.deleted_at IS NULL
 AND (c.allowance_deadline,c.uid,c.chunk_key)>($1,$2,$3)
 ORDER BY c.allowance_deadline,c.uid,c.chunk_key LIMIT 16`, after.Deadline, after.Owner, after.Key)
	if err != nil {
		return err
	}
	page, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (parkedPiece, error) {
		var p parkedPiece
		scanErr := row.Scan(&p.deadline, &p.owner, &p.key, &p.sid, &p.cid, &p.received)
		return p, scanErr
	})
	if err != nil {
		return err
	}
	if len(page) == 0 {
		*after = HeldCursor{}
		return nil
	}
	for _, item := range page {
		*after = HeldCursor{Deadline: item.deadline, Owner: item.owner, Key: item.key}
		err = s.queue.Tenant(ctx, item.owner, func(sc *queue.Scope) error {
			s.observePublication(ctx, sc.Admitting(), session.Session{ID: item.sid, ConversationID: item.cid}, item.received, rules.Held)
			if copier == nil {
				return nil
			}
			return s.preserveChunk(ctx, sc.Admitting(), session.IdempotencyKey(item.key), copier)
		})
		if err != nil && !errors.Is(err, queue.ErrErased) {
			return err
		}
	}
	return nil
}
