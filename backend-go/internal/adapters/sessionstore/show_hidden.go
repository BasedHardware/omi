package sessionstore

import (
	"context"
	"errors"
	"slices"
	"strings"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// waitingWords are the hidden words of a time. Nothing is published for an owner who refuses Go, so their words go on
// waiting. With only cloud sync off they come back without sound, as an accepted recording does. Words of a conversation
// that the owner deleted wait only to be erased. After hidden_until none are shown. Its end is asked about again a day later
// when nobody knows whether they may be erased (sessionprivacy.EndHidden), and that day does not bring them back either:
// they come back when the deletion is found open.
const waitingWords = `h.uid=$1 AND h.capture_start_s<$3 AND h.capture_end_s>$2 AND h.erase_asked_at IS NULL
	AND h.hidden_until>statement_timestamp() AND COALESCE(h.erase_wait_reason,'') NOT IN ('mark_gone','no_list')
	AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=h.uid AND p.refused)`

// An upload has a new copy, and its playable audio is saved from it within days. Give this sound as much time.
const agedCopiesSQL = `SELECT h.chunk_key FROM hidden_speech h WHERE ` + waitingWords + `
	AND h.object_generation<extract(epoch FROM statement_timestamp()-interval '24 hours')*1000000 ORDER BY h.chunk_key`

// A publication that is hiding words of that time holds its session. Wait for it, or what it hides would be missed.
// One that wrote its conversation and lost its own commit starts again: that write left the words out, and must not
// count as the one that shows them.
const awaitHidingSQL = `WITH late AS (
	SELECT uid,session_id FROM sessions s WHERE s.uid=$1 AND EXISTS (SELECT FROM session_chunks c
		WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.state='complete' AND c.capture_start_s<$3 AND c.capture_end_s>$2)
	ORDER BY s.session_id FOR NO KEY UPDATE
) UPDATE sessions s SET revision=s.revision+1 FROM late WHERE s.uid=late.uid AND s.session_id=late.session_id AND s.dirty_since IS NOT NULL`

const showSessionSQL = `WITH shown AS (
	DELETE FROM hidden_speech h WHERE h.uid=$1 AND h.chunk_key=ANY($2) RETURNING h.*
), opened AS (
	INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_result_at,dirty_since,revision)
	SELECT $1,$3,min(capture_start_s),max(capture_end_s),clock_timestamp(),clock_timestamp(),1 FROM shown
	RETURNING uid,session_id
) INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,received_at,state,route,object_uri,object_generation,
		metadata,result,result_revision,settled_at,staging_purge_at)
	SELECT c.uid,c.chunk_key,opened.session_id,c.capture_start_s,c.capture_end_s,c.received_at,'complete',c.route,c.object_uri,c.object_generation,
		c.metadata||jsonb_build_object('hidden_from',c.conversations),c.result,1,clock_timestamp(),
		CASE WHEN ` + keepNoAudio + ` THEN statement_timestamp() END FROM shown c, opened`

// ShowHidden brings back the words that a deletion hid between two capture times, and returns how many conversations
// they make. The deletion's mark must already say that its late sound may be shown, or the same words are hidden
// again. Words stay hidden when the mark of one of their deletions is gone: no publication could hide them again.
func (s *Store) ShowHidden(ctx context.Context, uid string, first, last float64, deletions OpenedDeletions) (sessions int, err error) {
	if there, tableErr := pg.HiddenSpeech(ctx, s.pool); tableErr != nil || !there {
		return 0, tableErr
	}
	err = s.queue.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		if renewErr := s.renewAged(ctx, a, first, last); renewErr != nil {
			return renewErr
		}
		sessions, err = s.showNow(ctx, a, first, last, deletions)
		return err
	})
	return sessions, err
}

func (s *Store) showNow(ctx context.Context, a queue.Admitting, first, last float64, deletions OpenedDeletions) (sessions int, err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return 0, err
	}
	defer rollbackSession(ctx, tx, &err)
	// A notice schedules the owner's audio that is there. It must not miss what this brings back.
	if _, err = tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", a.Tenant()); err != nil {
		return 0, err
	}
	if _, err = tx.Exec(ctx, awaitHidingSQL, a.Tenant(), first, last); err != nil {
		return 0, err
	}
	sessions, err = showWaiting(ctx, tx, a, first, last, deletions)
	if err != nil {
		return 0, err
	}
	return sessions, tx.Commit(ctx)
}

// renewAged commits each copy, so a call that ran out of time is not done again in vain.
func (s *Store) renewAged(ctx context.Context, a queue.Admitting, first, last float64) error {
	rows, err := s.pool.Query(ctx, agedCopiesSQL, a.Tenant(), first, last)
	if err != nil {
		return err
	}
	keys, err := pgx.CollectRows(rows, pgx.RowTo[session.IdempotencyKey])
	if err != nil {
		return err
	}
	for _, key := range keys {
		if _, _, renewErr := s.renewHidden(ctx, a, key); renewErr != nil {
			err = errors.Join(err, renewErr)
		}
	}
	return err
}

// OpenedDeletions knows whether an operator opened one of these deletions. It answers docstore.ErrDeletionMarkGone when
// nobody can tell (batchconv.SessionWriter).
type OpenedDeletions interface {
	Opened(ctx context.Context, a queue.Admitting, uid string, deletions []string) (bool, error)
}

type hiddenWords struct {
	Session   string
	Key       session.IdempotencyKey
	Deletions []string
}

// marked leaves out the words whose deletions are not all known.
func marked(ctx context.Context, a queue.Admitting, found []hiddenWords, deletions OpenedDeletions) (left []hiddenWords, err error) {
	gone := map[string]bool{}
	for _, w := range found {
		by := strings.Join(w.Deletions, "/")
		if _, asked := gone[by]; !asked {
			_, err = deletions.Opened(ctx, a, a.Tenant(), w.Deletions)
			gone[by] = errors.Is(err, docstore.ErrDeletionMarkGone)
			if err != nil && !gone[by] {
				return nil, err
			}
		}
		if !gone[by] {
			left = append(left, w)
		}
	}
	return left, nil
}

// showWaiting makes one session of the words that were hidden from one session.
func showWaiting(ctx context.Context, tx pgx.Tx, a queue.Admitting, first, last float64, deletions OpenedDeletions) (int, error) {
	uid := a.Tenant()
	rows, err := tx.Query(ctx, `SELECT h.session_id,h.chunk_key,h.hidden_by FROM hidden_speech h WHERE `+waitingWords+`
		ORDER BY h.session_id,h.capture_start_s,h.chunk_key FOR NO KEY UPDATE`, uid, first, last)
	if err != nil {
		return 0, err
	}
	found, err := pgx.CollectRows(rows, pgx.RowToStructByPos[hiddenWords])
	if err != nil {
		return 0, err
	}
	if found, err = marked(ctx, a, found, deletions); err != nil {
		return 0, err
	}
	sessions := 0
	for len(found) > 0 {
		n := slices.IndexFunc(found, func(w hiddenWords) bool { return w.Session != found[0].Session })
		if n < 0 {
			n = len(found)
		}
		keys := make([]session.IdempotencyKey, n)
		for i, w := range found[:n] {
			keys[i] = w.Key
		}
		if _, err = tx.Exec(ctx, showSessionSQL, uid, keys, keys[0].SessionID()); err != nil {
			return 0, err
		}
		sessions, found = sessions+1, found[n:]
	}
	return sessions, nil
}
