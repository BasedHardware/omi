package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// stagedAudio holds while a chunk's staged object should still exist, with time to
// send it. The bucket deletes objects at 14 days, and at 7 again from 2027-01-05.
// A chunk whose object is already gone is never sent. A GCS generation is the
// object's creation time, which can predate admission.
const stagedAudio = `(c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL
	AND LEAST(c.received_at,CASE WHEN c.object_generation>1000000000000000 THEN to_timestamp(c.object_generation/1000000.0) END)
		>statement_timestamp()-interval '13 days 20 hours')`

// neverSent is a chunk that failed only because its allowance hold ran out.
const neverSent = "(c.authorized_at IS NULL AND COALESCE(c.settled_at>=c.allowance_deadline,false))"

// reopenRoute is a failed chunk's next route, or NULL when it has no try left. $1 and
// $2 are nextRoute's.
const reopenRoute = `CASE WHEN ` + neverSent + ` THEN c.route WHEN c.authorized_at IS NOT NULL THEN ` + nextRoute + ` END`

// reopenFence holds whatever failed the chunk. A deleted or refused owner's chunk
// stays closed, as does one with no audio left. A refusal that was later lifted
// changed the owner's privacy generation. Journal and held-backfill chunks have their
// own handback.
const reopenFence = `c.state='failed' AND c.result IS NULL AND c.kind='external_upload' AND ` + stagedAudio + `
	AND s.journal_generation IS NULL AND NOT COALESCE(c.metadata ?| ARRAY['journal_content','hold_content'],false) AND ` + visibleSession + `
	AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
		AND p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0))`

// reopenedChunks counts reopened chunks by the route they failed on and their next.
type reopenedChunks struct {
	Route, Next session.Route
	Count       int
}

// reopenChunks returns failed chunks to work and reopens their sessions, as a late
// upload does. due is a constant query yielding uid, chunk_key, route and next, the
// route to try, with the chunk rows locked. The caller holds the owners' tenant locks
// and applies reopenFence and its own fences. args are due's parameters.
//
// A chunk that stays on its route keeps its attempts, and one that moves to the other
// vendor uses its second send, recorded with cause. A neverSent chunk starts fresh.
// A parked chunk stays parked. A send already counted against the owner is marked, so
// that completing the chunk adds nothing. After the commit, pass the counts to
// observeReopened.
func (s *Store) reopenChunks(ctx context.Context, tx pgx.Tx, due string, cause VendorFailure, args ...any) ([]reopenedChunks, error) {
	rows, err := tx.Query(ctx, `WITH due AS (`+due+`), reopened AS (
			UPDATE session_chunks c SET state='pending',route=d.next,reservation=NULL,reserved_at=NULL,lease_until=NULL,
				authorized_at=NULL,settled_at=NULL,paid=false,
				attempts=CASE WHEN d.next=d.route AND NOT `+neverSent+` THEN c.attempts ELSE 0 END,
				allowance_deadline=CASE WHEN NOT `+neverSent+` THEN c.allowance_deadline END,
				ready_at=CASE WHEN c.ready_at='infinity' AND NOT `+neverSent+` THEN c.ready_at ELSE statement_timestamp() END,
				metadata=`+retryMetadata(cause)+`-'failure_reason'||CASE WHEN c.paid AND NOT `+byokChunk+` THEN '{"metered":true}'::jsonb ELSE '{}'::jsonb END
			FROM due d WHERE c.uid=d.uid AND c.chunk_key=d.chunk_key
			RETURNING c.uid,c.session_id,d.route,d.next
		), sessions_reopened AS (
			UPDATE sessions s SET last_chunk_at=clock_timestamp(),empty_at=NULL,
				initialize_started_at=CASE WHEN s.empty_at IS NULL THEN s.initialize_started_at END
			FROM (SELECT DISTINCT uid,session_id FROM reopened) r WHERE s.uid=r.uid AND s.session_id=r.session_id
		) SELECT route,next,count(*) FROM reopened GROUP BY 1,2`, args...)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[reopenedChunks])
}

func (s *Store) observeReopened(cause VendorFailure, groups []reopenedChunks) {
	for _, g := range groups {
		s.observeInterruptedChunks(g.Route, cause, true, g.Count)
		if g.Route == session.GPU && g.Next == session.Modulate {
			for range g.Count {
				s.observeHandoverTo("modulate")
			}
		}
	}
}

// interruptedChunks are those an older worker failed for good after one vendor send,
// or after losing one GPU worker. Only a grant that ended without a transcript
// leaves both times on a failed row. Current workers write failure_reason. An owner
// handed back to Python or on an allowance hold keeps them closed.
const interruptedChunks = ` FROM session_chunks c JOIN sessions s USING(uid,session_id)
	JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
	WHERE c.authorized_at IS NOT NULL AND c.settled_at IS NOT NULL AND NOT COALESCE(c.metadata ? 'failure_reason',false)
	AND NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid
		AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1))
	AND (t.entitlement_check_at IS NULL OR ` + byokChunk + `) AND ` + reopenFence + ` AND ` + reopenRoute + ` IS NOT NULL`

// ReopenInterrupted gives up to limit interrupted chunks their next try, oldest
// first, under the same bounds as ExpireAuthorized: one more vendor send, or the
// GPU attempts left and then the vendors.
func (s *Store) ReopenInterrupted(ctx context.Context, gpuAttempts, limit int) error {
	var groups []reopenedChunks
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// A handback seals an epoch under the tenant lock. Take that lock first, so
		// that the next statement sees every seal and none can start until commit.
		rows, err := tx.Query(ctx, `SELECT t.uid FROM queue_tenants t WHERE t.uid IN (
				SELECT d.uid COLLATE "default" FROM (SELECT c.uid`+interruptedChunks+` ORDER BY c.received_at,c.chunk_key LIMIT $3) d)
			ORDER BY t.uid FOR NO KEY UPDATE SKIP LOCKED`, gpuAttempts, s.SecondTranscriber, limit)
		if err != nil {
			return err
		}
		owners, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil || len(owners) == 0 {
			return err
		}
		groups, err = s.reopenChunks(ctx, tx, `SELECT c.uid,c.chunk_key,c.route,`+reopenRoute+` AS next`+interruptedChunks+` AND c.uid=ANY($4)
			ORDER BY c.received_at,c.chunk_key LIMIT $3 FOR UPDATE OF c SKIP LOCKED`, chunkRecovered, gpuAttempts, s.SecondTranscriber, limit, owners)
		return err
	})
	if err == nil {
		s.observeReopened(chunkRecovered, groups)
	}
	return err
}
