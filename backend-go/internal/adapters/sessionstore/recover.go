package sessionstore

import (
	"context"
	"errors"
	"math"
	"slices"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Recovery is the list of pieces that may get one more vendor send. It is collected once
// per tenure of the recovery lock and lives in memory. What was sent is on the pieces.
type Recovery struct {
	Pieces []RecoveryPiece
	Sent   int // pieces this or an earlier tenure already sent
	next   int64
	blocks int64
}

// RecoveryPiece is one failed piece whose audio is still staged.
type RecoveryPiece struct {
	UID, Key, SessionID string
	Route               session.Route
	Seconds             float64
	Copied              time.Time // the bucket deletes the copy 14 days later
	conversation        string
	object              session.ObjectRef
	start, end          float64
	extra               bool
}

// RecoveryOutcome says what a check or a send did with one piece.
type RecoveryOutcome string

const (
	// RecoverySendable passed every check. Nothing was changed.
	RecoverySendable RecoveryOutcome = "sendable"
	// RecoverySent was reopened for its one more send.
	RecoverySent RecoveryOutcome = "sent"
	// RecoveryRefused is deleted, private, held, handed back, or already settled.
	RecoveryRefused RecoveryOutcome = "refused"
	// RecoveryNotShown has no conversation its owner sees now, so its words could add one.
	RecoveryNotShown RecoveryOutcome = "not_shown"
	// RecoveryRecording has no finished conversation around the piece yet, so its words could
	// start one or change notes.
	RecoveryRecording RecoveryOutcome = "recording"
	// RecoveryCopyGone has lost its audio.
	RecoveryCopyGone RecoveryOutcome = "copy_gone"
	// RecoveryUnknown had a check that could not answer, or a row someone else holds.
	RecoveryUnknown RecoveryOutcome = "unknown"
)

const recoveryBlocks = 1000

const recoveredMark = `{"vendor_resend":"recovered"}`

// Reads the table once in storage order: about 0.2 s for a range, where reading
// 7 million rows by key would be one random read each.
const recoveryRange = `SELECT uid,chunk_key,COALESCE(metadata @> '` + recoveredMark + `',false) FROM session_chunks
 WHERE ctid>=$1::text::tid AND ctid<$2::text::tid AND (metadata @> '` + recoveredMark + `'
 OR state='failed' AND authorized_at IS NOT NULL AND settled_at IS NOT NULL AND result IS NULL
 AND kind='external_upload' AND object_uri IS NOT NULL AND staging_purge_at IS NULL
 AND NOT COALESCE(metadata ? 'failure_reason',false))`

// Unlike paid release, even a partially drained sealed epoch stays closed.
const interrupted = ` FROM session_chunks c JOIN sessions s USING(uid,session_id)
 JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
 WHERE c.uid=$1 AND c.chunk_key=$2 AND c.state='failed' AND c.result IS NULL AND c.result_revision IS NULL
 AND c.authorized_at IS NOT NULL AND c.settled_at IS NOT NULL AND ` + recoveryFences + `
 AND CASE WHEN $3 THEN NOT ` + keepNoAudio + ` AND ` + secondError + ` AND c.metadata ? 'second_error_due' AND c.ready_at<=statement_timestamp()
 ELSE NOT COALESCE(c.metadata ?| ARRAY['failure_reason','vendor_job'],false)
 AND (c.route='gpu' AND NOT ` + resent + ` OR ` + mayResend + `) END`

const recoveryFences = commonRecoveryFences + " AND " + expiredFence
const commonRecoveryFences = `c.object_uri IS NOT NULL AND c.object_uri<>''
 AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
 AND NOT ` + parkedChunk + ` AND t.entitlement_check_at IS NULL
 AND s.journal_generation IS NULL AND c.backfill_revision IS NULL
 AND NOT COALESCE(c.metadata ?| ARRAY['journal_generation','journal_content','hold_content'],false)
 AND ` + visibleSession + `
 AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.deleting)
 AND NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1))
 AND NOT EXISTS (SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked
 AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))`

// addsNothingNew is a published conversation with its one summary done. Words for
// anything else could add a conversation, notes, tasks or a notification.
const addsNothingNew = `(s.conversation_id IS NOT NULL AND s.empty_at IS NULL AND s.closed_at IS NULL AND s.revision>0
 AND (s.live OR s.summary_at IS NOT NULL))`

const recoveryPiece = `SELECT c.session_id,c.route,c.object_uri,c.object_generation,c.capture_start_s,c.capture_end_s,
 CASE WHEN c.object_generation>1000000000000000 THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END,
 COALESCE(s.conversation_id,''),` + addsNothingNew + interrupted

// The mark allows exactly one more vendor send, whichever worker failed before: resent
// ends mayResend, so a restart or a second failure cannot send it again. phone_retry keeps
// the words with this session if the owner edits the conversation first.
// vendor_skip prevents an older worker without the final privacy checks from
// sending the piece. Only legacy recoveries may have metered the failed call.
const recoverSQL = `WITH due AS (
 SELECT c.uid,c.chunk_key,CASE WHEN c.route='gpu' THEN 'modulate' ELSE ` + otherVendor + ` END AS next` + interrupted + `
 AND ` + addsNothingNew + ` AND c.object_generation=$4 AND c.object_uri=$5 FOR UPDATE OF c SKIP LOCKED
 ), reopened AS (
 UPDATE session_chunks c SET state='pending',route=d.next,reservation=NULL,reserved_at=NULL,lease_until=NULL,
 authorized_at=NULL,settled_at=NULL,paid=false,ready_at=statement_timestamp(),attempts=0,
 metadata=CASE WHEN $3 THEN (c.metadata-'second_error_due'-'vendor_job'-'failure_reason')
 ||'{"vendor_resend":"second_error","vendor_skip":true}'::jsonb
 WHEN c.route='gpu' THEN (COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans')||jsonb_build_object('gpu_handover',
 jsonb_build_array(jsonb_build_object('start',0,'end',c.capture_end_s-c.capture_start_s))) ELSE COALESCE(c.metadata,'{}'::jsonb) END
 ||CASE WHEN $3 THEN '{}'::jsonb ELSE '` + recoveredMark + `'::jsonb END||'{"phone_retry":true}'::jsonb
 ||CASE WHEN NOT $3 AND c.paid AND NOT ` + byokChunk + ` THEN '{"recovery_metered":true}'::jsonb ELSE '{}'::jsonb END
 FROM due d WHERE c.uid=d.uid AND c.chunk_key=d.chunk_key RETURNING c.uid,c.session_id)
 UPDATE sessions SET last_chunk_at=clock_timestamp()
 WHERE (uid,session_id) IN (SELECT uid,session_id FROM reopened)`

// CollectRecovery reads the next range of the table into the list and reports whether it
// was the last. A piece rewritten by another worker during the walk may be missed.
func (s *Store) CollectRecovery(ctx context.Context, conn *pgx.Conn, r *Recovery) (bool, error) {
	if r.blocks == 0 {
		if _, err := conn.Exec(ctx, "SET statement_timeout='5s'"); err != nil {
			return false, err
		}
		if err := conn.QueryRow(ctx, "SELECT pg_relation_size('session_chunks')/current_setting('block_size')::bigint").Scan(&r.blocks); err != nil {
			return false, err
		}
	}
	if r.next >= r.blocks {
		return true, nil
	}
	rows, err := conn.Query(ctx, recoveryRange, tid(r.next), tid(r.next+recoveryBlocks))
	if err != nil {
		return false, err
	}
	type entry struct {
		UID, Key string
		Sent     bool
	}
	found, err := pgx.CollectRows(rows, pgx.RowToStructByPos[entry])
	if err != nil {
		return false, err
	}
	for _, f := range found {
		if f.Sent {
			r.Sent++
			continue
		}
		p := RecoveryPiece{UID: f.UID, Key: f.Key}
		if ok, _, readErr := readRecovery(ctx, conn, &p); readErr != nil {
			return false, readErr
		} else if ok {
			r.Pieces = append(r.Pieces, p)
		}
	}
	r.next += recoveryBlocks
	if r.next < r.blocks {
		return false, nil
	}
	// The audio that is deleted first goes first.
	slices.SortFunc(r.Pieces, func(a, b RecoveryPiece) int { return a.Copied.Compare(b.Copied) })
	return true, nil
}

func tid(block int64) string { return "(" + strconv.FormatInt(block, 10) + ",0)" }

// readRecovery fills p from its current rows. It reports whether every SQL check allows a
// send, and whether the words would then join a conversation already published.
func readRecovery(ctx context.Context, conn *pgx.Conn, p *RecoveryPiece) (allowed, joins bool, err error) {
	err = conn.QueryRow(ctx, recoveryPiece, p.UID, p.Key, p.extra).Scan(&p.SessionID, &p.Route, &p.object.URI, &p.object.Generation, &p.start, &p.end, &p.Copied, &p.conversation, &joins)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, false, nil
	}
	p.Seconds = p.end - p.start
	return err == nil, joins, err
}

// Recover checks one listed piece again and, with send, reopens it for one more vendor send.
// The vendor worker repeats its own allowance, privacy and deletion checks before that send.
func (s *Store) Recover(ctx context.Context, conn *pgx.Conn, p *RecoveryPiece, send bool) (RecoveryOutcome, error) {
	allowed, joins, err := readRecovery(ctx, conn, p)
	if err != nil || !allowed {
		return RecoveryRefused, err
	}
	if !joins && p.extra {
		return RecoveryRecording, nil // it may be published or summarized later, so ask again
	}
	if !joins {
		return RecoveryNotShown, nil
	}
	outcome := RecoveryUnknown
	err = s.queue.Tenant(ctx, p.UID, func(scope *queue.Scope) error {
		var scopeErr error
		outcome, scopeErr = s.recoverPiece(ctx, conn, scope.Admitting(), p, send)
		return scopeErr
	})
	if errors.Is(err, queue.ErrErased) {
		return RecoveryRefused, nil
	}
	return outcome, err
}

func (s *Store) recoverPiece(ctx context.Context, conn *pgx.Conn, a queue.Admitting, p *RecoveryPiece, send bool) (RecoveryOutcome, error) {
	switch err := s.CheckVendorDeletion(ctx, a, session.IdempotencyKey(p.Key), ""); {
	case errors.Is(err, session.ErrDeleted), errors.Is(err, docstore.ErrSpanOverlap), errors.Is(err, docstore.ErrSpanUnknown):
		return RecoveryRefused, nil
	case err != nil:
		return RecoveryUnknown, ctx.Err()
	}
	switch seen, err := s.ownerSees(ctx, a, p); {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return RecoveryRefused, nil
	case err != nil:
		return RecoveryUnknown, ctx.Err()
	case seen != RecoverySendable:
		return seen, nil
	}
	copies, err := s.Copies.Stored(ctx, a, []session.Chunk{{UID: p.UID, Key: session.IdempotencyKey(p.Key), SessionID: p.SessionID, Object: p.object}})
	switch {
	case err != nil:
		return RecoveryUnknown, ctx.Err()
	case copies[0] == session.CopyBarred:
		return RecoveryRefused, nil
	case copies[0] == session.NoCopy:
		return RecoveryCopyGone, nil
	case !send:
		return RecoverySendable, nil
	}
	outcome := RecoveryUnknown
	// Lock the tenant first, so a concurrent handback's engine seal is visible to the
	// statement that takes the chunk.
	err = pgx.BeginFunc(ctx, conn, func(tx pgx.Tx) error {
		var locked string
		if lockErr := tx.QueryRow(ctx, "SELECT uid FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE SKIP LOCKED", p.UID).Scan(&locked); errors.Is(lockErr, pgx.ErrNoRows) {
			return nil
		} else if lockErr != nil {
			return lockErr
		}
		if p.extra {
			if budgetErr := reserveFinal(ctx, tx, p.Seconds); budgetErr != nil {
				return budgetErr
			}
		}
		tag, updateErr := tx.Exec(ctx, recoverSQL, p.UID, p.Key, p.extra, p.object.Generation, p.object.URI)
		if updateErr == nil && tag.RowsAffected() == 0 {
			return errNoReopen
		}
		if updateErr != nil {
			return updateErr
		}
		outcome = RecoverySent
		return retake(ctx, tx, p.UID, p.Key)
	})
	if errors.Is(err, errNoReopen) {
		return RecoveryUnknown, nil
	}
	if err != nil {
		return RecoveryUnknown, err
	}
	return outcome, nil
}

// mayStore says whether the owner still lets Omi keep audio: storage on, no change of
// protection level under way, a level this engine knows, and no legal hold.
func mayStore(tx docstore.TenantReadTx) (bool, error) {
	var user map[string]any
	if ok, err := tx.Get(nil, &user); err != nil || !ok {
		return false, err
	}
	sync, set := user["private_cloud_sync_enabled"]
	level, configured := user["data_protection_level"]
	if set && sync != true || user["migration_status"] != nil || configured && level != "standard" && level != "enhanced" {
		return false, nil
	}
	return tx.HoldClear()
}

// ownerSees reads the conversation the words would join. For a live recording that is the
// finished card around the piece. The write that adds the words checks the same card again
// (batchconv.SessionWriter.withoutHomeless).
func (s *Store) ownerSees(ctx context.Context, a queue.Admitting, p *RecoveryPiece) (RecoveryOutcome, error) {
	seen := RecoveryNotShown
	err := s.Plans.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		if p.extra {
			if allowed, err := mayStore(tx); err != nil || !allowed {
				seen = RecoveryRefused
				return err
			}
		}
		var row, card map[string]any
		found, err := tx.Get([]string{"conversations", p.conversation}, &row)
		if err != nil || !found || row["deleted"] == true || row["discarded"] == true ||
			row["sync_merged_into"] != nil && row["sync_merged_into"] != "" {
			return err
		}
		if row["recording"] != true {
			seen = RecoverySendable
			return nil
		}
		seen = RecoveryRecording
		start, end := instant(p.start), instant(p.end)
		id := rules.ClaimedWhole(row, start, end)
		if id == "" {
			return nil
		}
		if found, err = tx.Get([]string{"conversations", id}, &card); found && rules.TakesRescuedWords(card, start, end, s.Plans.Clock.Now()) {
			seen = RecoverySendable
		}
		return err
	})
	if err != nil {
		return RecoveryUnknown, err
	}
	return seen, nil
}

func instant(seconds float64) time.Time { return time.UnixMicro(int64(math.Round(seconds * 1e6))) }
