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
	if row["audio_retention_policy"] != "unbounded" || user["private_cloud_sync_enabled"] != true || row["private_cloud_sync_enabled"] != true ||
		user["migration_status"] != nil ||
		row["sync_merged_into"] != nil || session.RetainedCapture(row) {
		return false
	}
	if level := user["data_protection_level"]; level != "standard" && level != "enhanced" {
		return false
	}
	for _, data := range []map[string]any{user, row} {
		for _, flag := range []string{"kept_on_device", "storage_off", "retention_ambiguous", "v3_audio_purge_pending", "v3_audio_erased", "deleted", "discarded"} {
			if value, ok := data[flag]; ok && value != false {
				return false
			}
		}
		if policy, ok := data["audio_retention_policy"]; ok && policy != "unbounded" {
			return false
		}
		if data["retention_days"] != nil || data["deleted_spans"] != nil || data["send_blocked_spans"] != nil ||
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

const heldCandidate = `SELECT c.object_uri,c.object_generation,COALESCE(s.conversation_id,NULLIF(s.target_conversation_id,''))
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 JOIN session_owner_privacy p ON p.uid=c.uid
 WHERE c.uid=$1 AND c.chunk_key=$2 AND c.state='pending' AND c.ready_at='infinity'
 AND c.allowance_deadline>statement_timestamp() AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL
 AND COALESCE(s.conversation_id,NULLIF(s.target_conversation_id,'')) IS NOT NULL
 AND s.deleted_at IS NULL AND s.empty_at IS NULL AND NOT p.refused AND NOT p.deleting AND NOT p.purge_staging
 AND p.generation::text=COALESCE(c.metadata->>'privacy_generation','0')
 AND NOT ` + byokChunk + `
 AND NOT COALESCE(c.metadata ?| array['audio_retention_days','retention_days','audio_expires_at','retention_until','expires_at'],false)
 AND COALESCE(c.metadata->>'audio_retention_policy','unbounded')='unbounded'
 AND c.audio_state IS NULL AND c.retention_ambiguous IS NOT TRUE
 AND COALESCE(c.metadata->>'kept_on_device','false')='false'
 AND COALESCE(c.metadata->>'storage_off','false')='false'
 AND NOT EXISTS(SELECT FROM session_privacy_purges x WHERE x.uid=c.uid AND
 (x.finished_at IS NULL OR x.conversation_id IN(s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))))
 AND NOT EXISTS(SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked AND
 r.conversation_id IN(s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))
 AND ` + recordPermission

const heldSource = heldCandidate + ` AND c.metadata ? 'coldline_intent' FOR UPDATE OF c SKIP LOCKED`

// The claim commits before any external write. An ambiguous copy result, crash
// or failed final fence leaves the deterministic held prefix owed to the eraser.
// An active attempt holds the chunk row and the shared owner lock.
const claimHeld = `UPDATE session_chunks c SET metadata=coalesce(metadata,'{}'::jsonb)||
 jsonb_build_object('coldline_intent',statement_timestamp())
 WHERE uid=$1 AND chunk_key=$2 AND state='pending' AND ready_at='infinity'
 AND allowance_deadline>statement_timestamp() AND ` + copyDue + `
 AND EXISTS (` + heldCandidate + ` FOR UPDATE OF c SKIP LOCKED)`

const copyDue = `NOT COALESCE(c.metadata ? 'coldline_intent',false)
 AND COALESCE((c.metadata#>>'{coldline_refusal,until}')::timestamptz,'-infinity')<=statement_timestamp()`

// Refusals belong to this owner's chunk, across workers and restarts. Release
// removes the marker, and deletion removes the row. Never cache an approval.
func refuseHeld(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, copied bool) error {
	_, err := tx.Exec(ctx, `UPDATE session_chunks SET metadata=
 (CASE WHEN $3 THEN metadata ELSE metadata-'coldline_intent' END)||
 jsonb_build_object('coldline_refusal',jsonb_build_object('reason','storage_policy',
 'until',statement_timestamp()+interval '6 hours')) WHERE uid=$1 AND chunk_key=$2`, uid, key, copied)
	if err != nil {
		return err
	}
	return tx.Commit(ctx)
}

func (s *Store) preserveChunk(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, copier HeldCopier) (err error) {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	uid := a.Tenant()
	tag, err := s.pool.Exec(ctx, claimHeld, uid, key)
	if err != nil || tag.RowsAffected() == 0 {
		return err
	}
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
	if ok, e := s.permitsHeld(ctx, a, cid); e != nil {
		return e
	} else if !ok {
		return refuseHeld(ctx, tx, uid, key, false)
	}
	dst, err := copier.CopyHeld(ctx, a, key, src)
	if err != nil {
		return err
	}
	var current session.ObjectRef
	var conversation string
	err = tx.QueryRow(ctx, heldSource, uid, key).Scan(&current.URI, &current.Generation, &conversation)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil
	}
	if err != nil || current != src || conversation != cid {
		return err
	}
	if ok, e := s.permitsHeld(ctx, a, cid); e != nil {
		return e
	} else if !ok {
		return refuseHeld(ctx, tx, uid, key, true)
	}
	// Keep ready_at=infinity. The existing allowance release owns that decision.

	_, err = tx.Exec(ctx, `UPDATE session_chunks SET object_uri=$3,object_generation=$4,allowance_deadline=NULL,
 metadata=metadata-'coldline_intent'-'coldline_refusal'
 WHERE uid=$1 AND chunk_key=$2`, uid, key, dst.URI, dst.Generation)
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
	heldAt               *time.Time
}

// PreserveHeld checks one bounded page of parked chunks.
func (s *Store) PreserveHeld(ctx context.Context, after *HeldCursor, copier HeldCopier) error {
	var item parkedPiece
	err := s.pool.QueryRow(ctx, `SELECT c.allowance_deadline,c.uid,c.chunk_key,c.session_id,
 COALESCE(s.conversation_id,NULLIF(s.target_conversation_id,''),s.session_id),(c.metadata->>'allowance_held_at')::timestamptz
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.state='pending' AND c.allowance_deadline>now() AND c.ready_at='infinity' AND s.deleted_at IS NULL
 AND COALESCE(s.conversation_id,NULLIF(s.target_conversation_id,'')) IS NOT NULL
 AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND `+copyDue+`
 AND (c.allowance_deadline,c.uid,c.chunk_key)>($1,$2,$3)
 ORDER BY c.allowance_deadline,c.uid,c.chunk_key LIMIT 1`, after.Deadline, after.Owner, after.Key).Scan(
		&item.deadline, &item.owner, &item.key, &item.sid, &item.cid, &item.heldAt)
	if errors.Is(err, pgx.ErrNoRows) {
		*after = HeldCursor{}
		return nil
	}
	if err != nil {
		return err
	}
	*after = HeldCursor{Deadline: item.deadline, Owner: item.owner, Key: item.key}
	err = s.queue.Tenant(ctx, item.owner, func(sc *queue.Scope) error {
		if item.heldAt != nil {
			s.observePublication(ctx, sc.Admitting(), session.Session{ID: item.sid, ConversationID: item.cid}, *item.heldAt, rules.Held)
		}
		return s.preserveChunk(ctx, sc.Admitting(), session.IdempotencyKey(item.key), copier)
	})
	if errors.Is(err, queue.ErrErased) {
		return nil
	}
	return err
}
