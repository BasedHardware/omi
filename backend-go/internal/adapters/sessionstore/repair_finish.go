package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// FinishCursor includes a session when a page ends inside one recording.
type FinishCursor struct {
	UID, Conversation, Session string
}

// FinishPage limits the retention keys before looking up sessions. Old workers
// may have closed a silence-only session and cleared its conversation_id.
func (s *Store) FinishPage(ctx context.Context, after FinishCursor) ([]PublicationTarget, FinishCursor, error) {
	rows, err := s.pool.Query(ctx, `WITH page AS MATERIALIZED (
 SELECT uid,conversation_id,blocked FROM session_record_retention
 WHERE (uid,conversation_id)>=($1,$2) AND ($3::text<>'' OR (uid,conversation_id)>($1,$2))
 ORDER BY uid,conversation_id LIMIT 64)
 SELECT p.uid,p.conversation_id,COALESCE(s.session_id,'') FROM page p
 LEFT JOIN sessions s ON NOT p.blocked AND s.uid=p.uid AND s.target_conversation_id=p.conversation_id
 AND s.target_conversation_id<>'' AND s.kind='native_record' AND s.deleted_at IS NULL AND s.closed_at IS NULL
 AND s.revision=s.flushed AND s.dirty_since IS NULL
 AND ((p.uid,p.conversation_id)>($1,$2) OR s.session_id>$3)
 ORDER BY p.uid,p.conversation_id,s.session_id`, after.UID, after.Conversation, after.Session)
	if err != nil {
		return nil, after, err
	}
	defer rows.Close()
	var next FinishCursor
	var targets []PublicationTarget
	for rows.Next() {
		var id string
		if err := rows.Scan(&next.UID, &next.Conversation, &id); err != nil {
			return nil, after, err
		}
		if id != "" {
			targets = append(targets, PublicationTarget{UID: next.UID, ID: id})
			// Skip irrelevant keys cheaply, but keep the remote work bounded.
			if len(targets) == 8 {
				next.Session = id
				break
			}
		}
	}
	return targets, next, rows.Err()
}

// FinishWriter only fills in missing Finish evidence. It never replaces text.
type FinishWriter interface {
	RepairFinish(context.Context, queue.Admitting, session.Session, []session.FinishPart) (bool, error)
}

// RepairFinish uses the publication locks and never settles a lease again.
// A nonempty ID needs a separate check before offering a transcript notice.
func (s *Store) RepairFinish(ctx context.Context, a queue.Admitting, id string, writer FinishWriter) (held string, err error) {
	if err = a.Err(); err != nil {
		return "", err
	}
	uid := a.Tenant()
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return "", err
	}
	defer rollbackSession(ctx, tx, &err)
	if err = lockPublication(ctx, tx, session.Session{UID: uid, ID: id, Kind: session.NativeRecord}); err != nil {
		return "", err
	}
	row, _, err := readSession(ctx, tx, uid, id, true)
	if err != nil || row.Kind != session.NativeRecord || !row.Drained || !row.DeletedAt.IsZero() || row.Revision != row.Flushed || !row.DirtySince.IsZero() {
		return "", err
	}
	if row.Metadata.ConversationID == "" || row.ConversationID != "" && row.ConversationID != row.Metadata.ConversationID {
		return "", nil
	}
	row.ConversationID = row.Metadata.ConversationID
	chunks, err := finishParts(ctx, tx, row)
	if err != nil || len(chunks) == 0 {
		return row.ConversationID, err
	}
	done, err := writer.RepairFinish(ctx, a, row, chunks)
	if err != nil || !done {
		return "", err
	}
	// A legacy silent result never advanced the session. A matching Finish
	// in Firestore is also the receipt after a lost SQL commit.
	_, err = tx.Exec(ctx, `WITH repaired AS (
 UPDATE sessions SET revision=GREATEST(revision,1),flushed=GREATEST(flushed,1),
 empty_at=NULL,conversation_id=target_conversation_id
 WHERE uid=$1 AND session_id=$2 AND (revision=0 OR empty_at IS NOT NULL OR conversation_id IS NULL))
 UPDATE session_chunks SET result_revision=GREATEST($3::bigint,1)
 WHERE uid=$1 AND session_id=$2 AND result_revision IS NULL AND state='complete' AND result IS NULL`, uid, id, row.Revision)
	if err != nil {
		return "", err
	}
	return "", tx.Commit(ctx)
}

func finishParts(ctx context.Context, tx pgx.Tx, row session.Session) ([]session.FinishPart, error) {
	rows, err := tx.Query(ctx, `SELECT c.capture_start_s,c.capture_end_s,c.result IS NOT NULL,
 c.kind='native_record' AND c.state='complete' AND (c.result IS NOT NULL OR c.speech_seconds=0)
 AND NOT `+retriedEmptyGPU+`
 AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.uid=$1 AND c.session_id=$2 AND s.closed_at IS NULL ORDER BY c.capture_start_s`, row.UID, row.ID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var parts []session.FinishPart
	for rows.Next() {
		var part session.FinishPart
		var ok bool
		if err := rows.Scan(&part.Start, &part.End, &part.HasResult, &ok); err != nil || !ok {
			return nil, err
		}
		parts = append(parts, part)
	}
	return parts, rows.Err()
}
