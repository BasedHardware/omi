package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Staged audio is deleted seven days after its upload. Leave time to send it.
const stagedAudio = "c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND c.received_at>statement_timestamp()-interval '6 days 20 hours'"

// failedVendorSend is a chunk an older worker failed for good after one vendor
// send. Only a grant that ended without a transcript leaves authorized_at on a
// failed vendor row. A privacy refusal does too, so the owner's privacy
// generation must be the one the chunk was admitted under. Current workers write
// failure_reason once both sends are used. Journal, held-backfill and recording
// failures have their own handback and stay closed.
const failedVendorSend = `c.state='failed' AND c.authorized_at IS NOT NULL AND c.settled_at IS NOT NULL AND c.result IS NULL
	AND c.kind='external_upload' AND ` + stagedAudio + ` AND ` + mayResend + `
	AND NOT COALESCE(c.metadata ?| ARRAY['failure_reason','journal_content','hold_content'],false)
	AND s.journal_generation IS NULL AND ` + visibleSession + `
	AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
		AND p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0))
	AND NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid
		AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1))
	AND (t.entitlement_check_at IS NULL OR ` + byokChunk + `)`

const fromFailedVendorSend = ` FROM session_chunks c JOIN sessions s USING(uid,session_id)
	JOIN queue_tenants t ON t.uid=c.uid COLLATE "default" WHERE ` + failedVendorSend

// The one failed send was already counted as a paid call, so nothing is metered
// here. The chunk's session reopens as it does for a late upload.
const reopenVendorSQL = `WITH due AS (
		SELECT c.uid,c.chunk_key,c.route` + fromFailedVendorSend + ` AND c.uid=ANY($1)
		ORDER BY c.received_at,c.chunk_key LIMIT $2 FOR UPDATE OF c SKIP LOCKED
	), reopened AS (
		UPDATE session_chunks c SET state='pending',route=` + otherVendor + `,attempts=0,reservation=NULL,reserved_at=NULL,
			authorized_at=NULL,settled_at=NULL,paid=false,ready_at=statement_timestamp(),
			metadata=COALESCE(c.metadata,'{}'::jsonb)||'{"vendor_resend":"recovered"}'::jsonb
		FROM due d WHERE c.uid=d.uid AND c.chunk_key=d.chunk_key
		RETURNING c.uid,c.session_id,d.route
	), sessions_reopened AS (
		UPDATE sessions s SET last_chunk_at=clock_timestamp(),empty_at=NULL,
			initialize_started_at=CASE WHEN s.empty_at IS NULL THEN s.initialize_started_at END
		FROM (SELECT DISTINCT uid,session_id FROM reopened) r WHERE s.uid=r.uid AND s.session_id=r.session_id
	) SELECT route,count(*) FROM reopened GROUP BY route`

// ReopenFailedVendor gives up to limit chunks that failed on their first vendor
// send their second one, oldest first. The row counts the send, so a chunk
// reopens once.
func (s *Store) ReopenFailedVendor(ctx context.Context, limit int) error {
	counts := make(map[session.Route]int)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// A handback seals an epoch under the tenant lock. Take that lock first, so
		// that the next statement sees every seal and none can start until commit.
		rows, err := tx.Query(ctx, `SELECT t.uid FROM queue_tenants t WHERE t.uid IN (
				SELECT d.uid COLLATE "default" FROM (SELECT c.uid`+fromFailedVendorSend+` ORDER BY c.received_at,c.chunk_key LIMIT $1) d)
			ORDER BY t.uid FOR NO KEY UPDATE SKIP LOCKED`, limit)
		if err != nil {
			return err
		}
		owners, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil || len(owners) == 0 {
			return err
		}
		rows, err = tx.Query(ctx, reopenVendorSQL, owners, limit)
		if err != nil {
			return err
		}
		var route session.Route
		var count int
		_, err = pgx.ForEachRow(rows, []any{&route, &count}, func() error {
			counts[route] = count
			return nil
		})
		return err
	})
	if err != nil {
		return err
	}
	for route, count := range counts {
		s.observeInterruptedChunks(route, vendorRecovered, true, count)
	}
	return nil
}
