package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Staged audio is deleted seven days after its upload. Leave time to send it.
const stagedAudio = "c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND c.received_at>statement_timestamp()-interval '6 days 20 hours'"

// reopenFence holds whatever failed the chunk: a deleted, refused, handed-back or
// allowance-held owner's chunk stays closed, and so does one whose staged audio is
// gone. A refusal that was later lifted changed the owner's privacy generation.
const reopenFence = `c.state='failed' AND c.result IS NULL AND c.kind='external_upload' AND ` + stagedAudio + `
	AND s.journal_generation IS NULL AND ` + visibleSession + `
	AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
		AND p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0))
	AND NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid
		AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1))
	AND (t.entitlement_check_at IS NULL OR ` + byokChunk + `) AND ` + nextRoute + ` IS NOT NULL`

// oldInterruption is a chunk an older worker failed for good after one vendor send, or
// after losing one GPU worker. Only a grant that ended without a transcript leaves
// both times on a failed row; a failure the GPU reported leaves neither, and its
// audio is deleted. Current workers write failure_reason. Journal and held-backfill
// chunks have their own handback.
const oldInterruption = `c.authorized_at IS NOT NULL AND c.settled_at IS NOT NULL
	AND NOT COALESCE(c.metadata ?| ARRAY['failure_reason','journal_content','hold_content'],false)`

// ReopenInterrupted gives up to limit interrupted chunks their next try, oldest
// first, under the same bounds as ExpireAuthorized: one more vendor send, or the
// GPU attempts left and then the vendors.
func (s *Store) ReopenInterrupted(ctx context.Context, gpuAttempts, limit int) error {
	return s.reopenStaged(ctx, oldInterruption, chunkRecovered, gpuAttempts, limit)
}

// reopenStaged reopens failed chunks that match eligible, a condition on c, s and
// t, and records cause. The fences always apply. A chunk whose earlier send was
// already counted against its owner is marked, so that completing it adds nothing.
// Its session reopens as it does for a late upload.
func (s *Store) reopenStaged(ctx context.Context, eligible string, cause VendorFailure, gpuAttempts, limit int) error {
	from := ` FROM session_chunks c JOIN sessions s USING(uid,session_id)
		JOIN queue_tenants t ON t.uid=c.uid COLLATE "default" WHERE ` + reopenFence + " AND " + eligible
	type group struct {
		Route, Next session.Route
		Count       int
	}
	var groups []group
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// A handback seals an epoch under the tenant lock. Take that lock first, so
		// that the next statement sees every seal and none can start until commit.
		rows, err := tx.Query(ctx, `SELECT t.uid FROM queue_tenants t WHERE t.uid IN (
				SELECT d.uid COLLATE "default" FROM (SELECT c.uid`+from+` ORDER BY c.received_at,c.chunk_key LIMIT $3) d)
			ORDER BY t.uid FOR NO KEY UPDATE SKIP LOCKED`, gpuAttempts, s.SecondTranscriber, limit)
		if err != nil {
			return err
		}
		owners, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil || len(owners) == 0 {
			return err
		}
		rows, err = tx.Query(ctx, `WITH due AS (
				SELECT c.uid,c.chunk_key,c.route,`+nextRoute+` AS next`+from+` AND c.uid=ANY($4)
				ORDER BY c.received_at,c.chunk_key LIMIT $5 FOR UPDATE OF c SKIP LOCKED
			), reopened AS (
				UPDATE session_chunks c SET `+sendAgain+`,settled_at=NULL,paid=false,
					metadata=`+retryMetadata+`||CASE WHEN c.paid AND NOT `+byokChunk+` THEN '{"metered":true}'::jsonb ELSE '{}'::jsonb END
				FROM due d WHERE c.uid=d.uid AND c.chunk_key=d.chunk_key
				RETURNING c.uid,c.session_id,d.route,d.next
			), sessions_reopened AS (
				UPDATE sessions s SET last_chunk_at=clock_timestamp(),empty_at=NULL,
					initialize_started_at=CASE WHEN s.empty_at IS NULL THEN s.initialize_started_at END
				FROM (SELECT DISTINCT uid,session_id FROM reopened) r WHERE s.uid=r.uid AND s.session_id=r.session_id
			) SELECT route,next,count(*) FROM reopened GROUP BY 1,2`,
			gpuAttempts, s.SecondTranscriber, string(cause), owners, limit)
		if err != nil {
			return err
		}
		groups, err = pgx.CollectRows(rows, pgx.RowToStructByPos[group])
		return err
	})
	if err != nil {
		return err
	}
	for _, g := range groups {
		s.observeInterruptedChunks(g.Route, cause, true, g.Count)
		if g.Route == session.GPU && g.Next == session.Modulate {
			for range g.Count {
				s.observeHandoverTo("modulate")
			}
		}
	}
	return nil
}
