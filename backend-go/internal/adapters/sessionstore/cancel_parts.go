package sessionstore

import (
	"context"
	"slices"

	"github.com/jackc/pgx/v5"
)

// ownerStopped is a chunk whose owner deleted its upload before any text was written. The key
// lists the deleted uploads. Another upload may start the chunk again, which moves the list to
// owner_cancelled_before.
const ownerStopped = `COALESCE(c.metadata ? 'owner_cancelled',false)`

// stoppedBy is true for a chunk that this deleted upload ($2) stopped, even if reopened since.
const stoppedBy = `COALESCE(c.metadata->'owner_cancelled' ? $2 OR c.metadata->'owner_cancelled_before' ? $2,false)`

// stagedLeft is a chunk whose staged copy, or the original upload it came in, may still exist.
const stagedLeft = `(c.staging_purge_at IS NOT NULL OR c.object_uri IS NOT NULL)`

// reopenableStop is a stopped chunk that another upload may start again, once its copies are gone.
// An upload of one file held nothing but the audio its owner deleted, so that chunk stays closed.
// A larger upload also held recordings that the phone sends again, each on its own.
const reopenableStop = `(c.state='failed' AND ` + ownerStopped + ` AND NOT ` + stagedLeft + `
	AND NOT EXISTS (SELECT FROM jsonb_array_elements_text(c.metadata->'owner_cancelled') AS h(handle)
		WHERE COALESCE((c.upload_details->h.handle->>0)::integer,1)<2))`

const publishedText = `COALESCE(c.state='complete' AND c.result IS NOT NULL AND s.conversation_id IS NOT NULL
	AND COALESCE(c.result_revision,s.revision)<=s.flushed AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false),false)`

// neverWritten proves that no conversation has text of the chunk. It has none to write, or its
// session's first write was never begun: publication commits first_flush_started_at before it
// writes, so a lost answer of that write leaves the mark. A later write leaves no mark of its own,
// so text that waits behind it is not proven. A conversation that was closed under a write names
// the chunks it does not have, and those are blocked.
const neverWritten = `COALESCE((c.result_revision IS NULL AND (c.state<>'complete' OR c.result IS NULL))
	OR (s.flushed=0 AND s.first_flush_started_at IS NULL)
	OR c.metadata ? 'phone_retry_blocked',false)`

// endedWork is a chunk whose text no publication is waiting for: it has none, or its conversation
// refused it for good, after its owner edited, shared or merged that one. The refused text and its
// staged copy stay with that conversation's session, and its deletion erases them.
const endedWork = `(c.state IN ('silent','failed') OR (c.state='complete'
	AND (c.result IS NULL OR COALESCE(c.metadata ? 'phone_retry_blocked',false))))`

// mayStartAgain is a failed chunk that can still bring text without a new upload: a covered release
// reopens one whose hold ran out, and RetrySecondErrors and Recover send one again. All of them need
// the stored copy, so its age ends this.
const mayStartAgain = `COALESCE(c.state='failed' AND c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND ` + copyKept + `
	AND (` + expiredHold + ` OR c.metadata ? 'second_error_due'
		OR (c.authorized_at IS NOT NULL AND NOT COALESCE(c.metadata ? 'failure_reason',false))),false)`

// sharedChunk is audio that another upload brought too, and whose owner did not delete that one.
// An upload that is still arriving counts, and one whose receipt keeps an original with this audio.
const sharedChunk = `(EXISTS (SELECT FROM unnest(c.upload_ids) AS u(handle) WHERE u.handle<>$2
		AND NOT COALESCE(c.metadata->'owner_cancelled' ? u.handle OR c.metadata->'owner_cancelled_before' ? u.handle,false))
	OR EXISTS (SELECT FROM others r WHERE c.chunk_key=ANY(r.keys)
		AND NOT COALESCE(c.metadata->'owner_cancelled' ? r.handle OR c.metadata->'owner_cancelled_before' ? r.handle,false)))`

// As in statusSQL, look the handle up before filtering by owner.
const cancelPartsSQL = `WITH c AS MATERIALIZED (SELECT uid,session_id,chunk_key,kind,state,result,result_revision,metadata,
			upload_ids,staging_purge_at,staging_purge_if_refused_at,object_uri,object_generation,received_at,settled_at,
			authorized_at,allowance_deadline FROM session_chunks WHERE upload_ids @> ARRAY[$2::text]),
		others AS MATERIALIZED (SELECT r.handle,r.keys FROM session_external_receipts r WHERE r.uid=$1 AND r.handle<>$2
			AND r.keys && ARRAY(SELECT c.chunk_key FROM c WHERE c.uid=$1)
			AND (r.committed OR EXISTS (SELECT FROM session_external_parts p
				WHERE p.uid=r.uid AND p.content_id=r.content_id AND p.epoch=r.epoch)))
		SELECT c.chunk_key,COALESCE(c.session_id,''),COALESCE(s.conversation_id,''),
		` + stoppedBy + `,
		COALESCE(s.deleted_at IS NOT NULL,false),COALESCE(` + deletedBinding + `,false),
		` + publishedText + `,` + neverWritten + `,
		` + endedWork + ` AND NOT ` + mayStartAgain + `,
		c.kind<>'external_upload' OR s.journal_generation IS NOT NULL OR COALESCE(c.metadata ?| ` + serverHeldKeys + `,false),
		` + sharedChunk + `,
		` + stagedLeft + ` AND (s.deleted_at IS NOT NULL OR COALESCE(c.metadata->'owner_cancelled' ? $2,false)),
		COALESCE(s.empty_at IS NULL AND s.revision=0 AND ` + noActiveChunks + `,false)
		FROM c LEFT JOIN sessions s USING(uid,session_id) WHERE c.uid=$1 ORDER BY c.chunk_key`

type cancelPart struct {
	Key, Session, Conversation string
	Stopped                    bool
	// Deleted is a chunk of a deleted conversation, and Deleting also one whose cleanup is still queued.
	Deleted, Deleting bool
	// Published text is in a conversation. Unwritten text is proven to be in none. Neither may hold.
	Published, Unwritten bool
	// Ended work brings no text any more, unless its audio is sent again.
	Ended bool
	// Held is audio that another server record keeps too, and Shared that another upload brought too.
	Held, Shared bool
	// Owed is a copy that the cleanup has not erased, and Placeholder an empty conversation it has not removed.
	Owed, Placeholder bool
}

// closed is a part that this request or a deletion of its conversation has already ended for good.
func (p cancelPart) closed() bool { return p.Stopped || p.Deleted && p.Unwritten }

func (p cancelPart) erased() bool { return !p.Owed && (p.Deleted || !p.Placeholder) }

// stoppable is a part whose text is in no conversation, and which nobody else needs.
func (p cancelPart) stoppable() bool {
	return !p.Deleting && !p.Held && !p.Shared && p.Unwritten
}

// judge decides the whole upload at once. Published text is never taken back here, so the owner
// deletes its conversation, once nothing more of the upload can join it. Otherwise every open part
// is stopped, or none: whatever cannot be proven waits for the owner's next request.
func judge(parts []cancelPart) (out Cancellation, stop []string) {
	out = Cancellation{Outcome: CancelStopped, Erased: true}
	busy, live := false, false
	for _, p := range parts {
		switch {
		case p.closed():
			out.Erased = out.Erased && p.erased()
		case p.Published && !p.Deleting:
			out.Conversations = append(out.Conversations, p.Conversation)
		default:
			stop = append(stop, p.Key)
			busy = busy || !p.stoppable()
			live = live || p.Deleting || !p.Ended
		}
	}
	switch {
	case len(out.Conversations) > 0 && !live:
		slices.Sort(out.Conversations)
		return Cancellation{Outcome: CancelPublished, Erased: true, Conversations: slices.Compact(out.Conversations)}, nil
	case len(out.Conversations) > 0 || busy:
		return Cancellation{Outcome: CancelBusy}, nil
	}
	out.Erased = out.Erased && len(stop) == 0
	return out, stop
}

func cancelParts(ctx context.Context, tx pgx.Tx, uid, handle string) ([]cancelPart, error) {
	rows, err := tx.Query(ctx, cancelPartsSQL, uid, handle)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[cancelPart])
}

func sessionsOf(parts []cancelPart) []string {
	ids := []string{}
	for _, p := range parts {
		if p.Session != "" {
			ids = append(ids, p.Session)
		}
	}
	return slices.Compact(slices.Sorted(slices.Values(ids)))
}

// uploadFenceSQL reads both under the owner's privacy lock, which keeps the cleanup out.
const uploadFenceSQL = `WITH c AS MATERIALIZED (SELECT uid,metadata FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])
	SELECT EXISTS (SELECT FROM c WHERE c.uid=$1 AND ` + stoppedBy + `),
		EXISTS (SELECT FROM session_chunks c WHERE c.uid=$1 AND c.chunk_key=ANY($3) AND ` + ownerStopped + ` AND ` + stagedLeft + `)`
