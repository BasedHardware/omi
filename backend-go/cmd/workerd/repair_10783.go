package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func digestRecording(s string) string { h := sha256.Sum256([]byte(s)); return hex.EncodeToString(h[:]) }

type recordingDoc = map[string]any

func falseFailure(f, job recordingDoc, id string) bool {
	producer, _ := f["listen_batch_producer"].(recordingDoc)
	ext, _ := f["external_data"].(recordingDoc)
	if f["finalization_job_id"] != id || f["finalization_revision"] == nil || f["finalization_revision"] != job["finalization_revision"] ||
		f["finalization_status"] != "dead_letter" || f["status"] != "completed" || f["has_content"] != true || f["recording"] != true || f["v3_pending"] == true ||
		f["record_lane_owner"] != "batch_live_v1" || producer["version"] != int64(1) || f["record_audio_closed"] != true ||
		(f["server_batch_only"] != true && ext["server_batch_only"] != true) {
		return false
	}
	for _, k := range []string{"server_batch_audio_received", "record_wal_handoff_present", "record_upload_failed", "record_audio_partial", "backfilled", "historical", "pre_pairing_quarantined"} {
		if f[k] != nil && f[k] != false {
			return false
		}
	}
	tokens, _ := f["record_upload_sessions"].(recordingDoc)
	return len(tokens) == 0 && f["server_batch_audio_end"] == nil && (f["record_upload_revision"] == nil || f["record_upload_revision"] == int64(0))
}

// Apply only a settled SQL revision, and only single-source cards. A concurrent
// append cannot settle while the session is locked. Firestore retries reread
// the job, source, guards and all cards before staging the first change.
func repair10783(ctx context.Context, docs *docstore.Store, conn *pgx.Conn, c docstore.ScanRow, apply bool) (bool, error) {
	uid, _ := c.Fields["uid"].(string)
	cid, _ := c.Fields["conversation_id"].(string)
	id := strings.TrimPrefix(c.Path, "conversation_finalization_jobs/")
	if uid == "" || cid == "" || id == c.Path {
		return false, nil
	}
	opts := pgx.TxOptions{AccessMode: pgx.ReadOnly}
	if apply {
		opts.AccessMode = pgx.ReadWrite
	}
	sql, e := conn.BeginTx(ctx, opts)
	if e != nil {
		return false, e
	}
	defer sql.Rollback(ctx)
	var sid string
	var rev int64
	query := `SELECT session_id,revision FROM sessions s WHERE uid=$1 AND conversation_id=$2
 AND deleted_at IS NULL AND revision=flushed AND revision>0 AND dirty_since IS NULL
 AND EXISTS(SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.state='complete')
 AND NOT EXISTS(SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.state<>'complete')`
	if apply {
		query += " FOR UPDATE"
	}
	e = sql.QueryRow(ctx, query, uid, cid).Scan(&sid, &rev)
	if e == pgx.ErrNoRows {
		return false, nil
	}
	if e != nil {
		return false, e
	}
	changed := false
	e = docs.Fenced(ctx, maintenanceOwner(uid), uid, func(tx *docstore.Tx) error {
		changed = false
		_, job, e := maintenanceRead(tx, "conversation_finalization_jobs", id)
		if e != nil || job["uid"] != uid || job["conversation_id"] != cid || job["status"] != "dead_letter" || job["last_failure_code"] != "processing_failed" {
			return e
		}
		ref, f, e := maintenanceRead(tx, "users", uid, "conversations", cid)
		if e != nil || !falseFailure(f, job, id) || f["sync_batch_session_id"] != sid || f["sync_batch_session_revision"] != rev {
			return e
		}
		return repairCards(tx, uid, cid, id, ref, f, apply, &changed)
	})
	return changed, e
}

func repairCards(tx *docstore.Tx, uid, cid, id string, ref docstore.Ref, f recordingDoc, apply bool, changed *bool) error {
	ok, e := pushdrecord.Guard(tx, uid, f)
	if e != nil || !ok {
		return e
	}
	_, gone, e := maintenanceRead(tx, "users", uid, "deleted_conversations", cid)
	if e != nil || gone != nil {
		return e
	}
	claims, _ := f["claims"].([]any)
	if len(claims) == 0 || len(claims) > 20 {
		return nil
	}
	patches := map[docstore.Ref]recordingDoc{}
	for _, v := range claims {
		claim, _ := v.(recordingDoc)
		cardID, _ := claim["conversation_id"].(string)
		if cardID == "" || cardID == cid {
			return nil
		}
		_, gone, e := maintenanceRead(tx, "users", uid, "deleted_conversations", cardID)
		if e != nil || gone != nil {
			return e
		}
		cardRef, card, e := maintenanceRead(tx, "users", uid, "conversations", cardID)
		if e != nil {
			return e
		}
		sources, _ := card["v3_recording_ids"].([]any)
		end, _ := card["finished_at"].(time.Time)
		if len(sources) != 1 || sources[0] != cid || card["v3_derived"] != true || card["v3_process_failed"] != true || card["v3_process_failure_reason"] != "transcription" ||
			card["v3_unopened"] == true || card["source"] == "desktop" || card["backfilled"] == true || end.IsZero() || time.Since(end) < 72*time.Hour {
			return nil
		}
		ok, e := pushdrecord.Guard(tx, uid, card)
		if e != nil || !ok {
			return e
		}
		patch := recordingDoc{"v3_quiet_repair": true, "v3_process_failed": false, "v3_process_failure_reason": nil, "summary_retryable": false, "tile_state": "done"}
		covered, _ := card["summary_covers_through"].(time.Time)
		if card["v3_notes_written"] != true || covered.Before(end) {
			patch["tile_state"] = "writing"
			patch["v3_process_pending"] = true
			patch["v3_process_attempts"] = 0
			patch["v3_process_retry_after"] = nil
			patch["v3_notes_written"] = false
			patch["summary_covers_through"] = nil
		}
		patches[cardRef] = patch
	}
	syncRev, _ := f["sync_content_revision"].(int64)
	gen := fmt.Sprintf("%v:%d:%s", f["finalization_revision"], syncRev, id)
	itemRef, item, e := maintenanceRead(tx, "users", uid, "processing_attention_items", "conv-summary:"+cid+":"+digestRecording(gen)[:24])
	if e != nil {
		return e
	}
	*changed = true
	if !apply {
		return nil
	}
	if item["active"] == true {
		patches[itemRef] = recordingDoc{"active": false, "resolved_at": time.Now().UTC()}
	}
	for r, patch := range patches {
		if e = tx.Update(r, patch); e != nil {
			return e
		}
	}
	return tx.Update(ref, recordingDoc{"finalization_status": "completed", "summary_retryable": false})
}
