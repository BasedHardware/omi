package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// expiredHold is a chunk that failed only because its allowance hold ran out. A
// claim clears the deadline, so a row that still has one was never sent. Work
// stopped before its deadline failed for another reason. A privacy refusal leaves
// the staged copy due for cleanup, or already gone, whenever it came. Journal and
// held-backfill audio has its own handback.
const expiredHold = `(c.state='failed' AND c.settled_at>=c.allowance_deadline AND c.authorized_at IS NULL AND c.result IS NULL
	AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
	AND NOT COALESCE(c.metadata ?| ` + serverHeldKeys + `,false))`

const serverHeldKeys = "ARRAY['journal_generation','journal_content','hold_content']"

// bindingKeys tie a chunk to its recording. A second attempt keeps them: a saved
// match is what stops a deleted recording from coming back.
const bindingKeys = "ARRAY['conversation_id','untrusted_capture','client_device_id','device_target','device_unsaved_since']"

// reopenExpiredSQL starts an expired chunk again as its new upload describes it:
// that upload's audio, route and metadata, and no trace of the earlier hold.
// received_at stays, because deletions are compared with when the audio first came.
const reopenExpiredSQL = `WITH reopened AS (
	UPDATE session_chunks c SET state='pending',route=$3,object_uri=$4,object_generation=$5,attempts=0,
		settled_at=NULL,allowance_deadline=NULL,ready_at=statement_timestamp(),
		metadata=(COALESCE($6::jsonb,'{}'::jsonb)-` + bindingKeys + `)||COALESCE((SELECT jsonb_object_agg(key,value)
			FROM jsonb_each(c.metadata) WHERE key=ANY(` + bindingKeys + `)),'{}'::jsonb)
	FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND ` + expiredHold + ` AND ` + reopenScope + `
		AND NOT COALESCE($6::jsonb ?| ` + serverHeldKeys + `,false)
	RETURNING c.uid,c.session_id
) UPDATE sessions SET last_chunk_at=clock_timestamp(),` + reopenEmptySQL + `
	FROM reopened r WHERE sessions.uid=r.uid AND sessions.session_id=r.session_id
	RETURNING sessions.deleted_at IS NOT NULL`

// reopenExpired admits the new upload of an expired chunk. The caller then decides
// its allowance with the upload's new chunks, so both are judged and charged once.
func (s *Store) reopenExpired(ctx context.Context, tx pgx.Tx, row, c session.Chunk) (session.Chunk, bool, error) {
	if !s.SecondTranscriber || row.State != session.Failed || c.State != session.Pending {
		return row, false, nil
	}
	var deleted bool
	err := tx.QueryRow(ctx, reopenExpiredSQL, c.UID, c.Key, c.Route, c.Object.URI, c.Object.Generation, c.Metadata).Scan(&deleted)
	if errors.Is(err, pgx.ErrNoRows) {
		return row, false, nil
	}
	if err == nil && deleted {
		err = session.ErrDeleted
	}
	if err != nil {
		return row, false, err
	}
	s.observeHandoverTo("hold_expired")
	row, err = lookup(ctx, tx, c.UID, c.Key)
	return row, err == nil, err
}
