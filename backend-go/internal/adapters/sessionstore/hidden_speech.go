package sessionstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// Words that a deletion hid move to the table hidden_speech in the transaction that would have shown them, with a copy
// of their sound. The session log has them no more, so nothing that happens to a session can lose them, and nothing
// that reads one can show them.

const (
	// hidden_until: 30 days after the deletion, and never less than 14 whole days. Then sessionprivacy.EndHidden erases
	// the words and their sound.
	hiddenTerm  = "720 hours"
	hiddenLeast = "336 hours"
	// The bucket's age rule must never reach a copy, also when a worker is down for some days.
	hiddenCopyAge   = "72 hours"
	hiddenRetry     = "1 hour"
	hiddenRows      = 200
	hiddenRenewTime = 30 * time.Second
)

// HiddenSound keeps the staged audio of hidden words. An empty reference is a copy that is gone.
type HiddenSound interface {
	// Duplicate copies the audio of chunks under other keys, and answers in their order. It is repeated until every copy
	// of a publication is made, so it does not make one that is there.
	Duplicate(ctx context.Context, a queue.Admitting, chunks []session.Chunk, key func(session.Chunk) session.IdempotencyKey) ([]session.ObjectRef, error)
	// Renew gives a copy a new age, and returns the one that is there now.
	Renew(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, old session.ObjectRef) (session.ObjectRef, error)
}

// deletionReader is a writer that knows what the owner deleted.
type deletionReader interface {
	DeletedWords(context.Context, queue.Admitting, session.Session, []session.Chunk) (map[session.IdempotencyKey]session.DeletedWords, error)
}

// hiddenKey names the chunk that brings the hidden words of c back. A chunk that was purged and uploaded again is
// another row, and gets another name.
func hiddenKey(c session.Chunk) session.IdempotencyKey {
	sum := sha256.Sum256(fmt.Appendf(nil, "hidden-speech\x00%s\x00%s\x00%d", c.UID, c.Key, c.ReceivedAt.UnixMicro()))
	return session.IdempotencyKey(hex.EncodeToString(sum[:]))
}

// firstShown is a chunk whose words this publication shows for the first time.
func firstShown(row session.Session, c session.Chunk) bool {
	return row.Flushed == 0 || c.ResultRevision > row.Flushed
}

// hideWords takes the words that the owner deleted out of the chunks that are about to be shown, and returns what is
// left. An error leaves them in the session, neither shown nor hidden, for the next try.
func (s *Store) hideWords(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, chunks []rules.Captured[session.Chunk], writer session.ConversationWriter) (left []rules.Captured[session.Chunk], hid bool, err error) {
	reader, ok := writer.(deletionReader)
	if !ok {
		return chunks, false, nil
	}
	var fresh []session.Chunk
	for _, c := range chunks {
		if firstShown(row, c.Value) {
			fresh = append(fresh, c.Value)
		}
	}
	if len(fresh) == 0 {
		return chunks, false, nil
	}
	if there, tableErr := pg.HiddenSpeech(ctx, tx); tableErr != nil || !there {
		return chunks, false, tableErr
	}
	found, err := reader.DeletedWords(ctx, a, row, fresh)
	if err != nil || len(found) == 0 {
		return chunks, false, err
	}
	hide := slices.DeleteFunc(fresh, func(c session.Chunk) bool {
		_, gone := found[c.Key]
		return !gone
	})
	copies, err := s.copySound(ctx, tx, a, hide)
	if err != nil {
		return nil, false, err
	}
	for i, c := range hide {
		if err = hideChunk(ctx, tx, row.ConversationID, c, found[c.Key], copies[i]); err != nil {
			return nil, false, err
		}
	}
	for _, c := range chunks {
		words, gone := found[c.Value.Key]
		if gone && words.Shown == nil {
			continue
		}
		if gone {
			c.Value.Result = words.Shown
		}
		left = append(left, c)
	}
	return left, true, nil
}

// copySound copies the audio of the chunks, in their order. A chunk whose audio is gone has an empty copy, and so has
// every chunk of an owner whose stored audio goes (E2EE, cloud sync off): a notice schedules only the copies that are there.
func (s *Store) copySound(ctx context.Context, tx pgx.Tx, a queue.Admitting, chunks []session.Chunk) ([]session.ObjectRef, error) {
	// An erasure of the account takes this lock alone, and then lists the owner's copies.
	var open bool
	if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", a.Tenant()).Scan(&open); err != nil {
		return nil, err
	}
	if !open {
		return nil, queue.ErrDeferred
	}
	var refused, off bool
	if err := tx.QueryRow(ctx, "SELECT COALESCE(bool_or(refused),false),COALESCE(bool_or(purge_staging),false) FROM session_owner_privacy WHERE uid=$1",
		a.Tenant()).Scan(&refused, &off); err != nil {
		return nil, err
	}
	// The account waits for its deletion, which its owner can take back, or its protection level is being changed.
	// Nothing of it is published meanwhile (sessionprivacy.PublicationRefused), so nothing is hidden either.
	if refused && !off {
		return nil, queue.ErrDeferred
	}
	if off || s.HiddenSound == nil {
		return make([]session.ObjectRef, len(chunks)), nil
	}
	return s.HiddenSound.Duplicate(ctx, a, chunks, hiddenKey)
}

const (
	// noSound is true for an owner with E2EE or cloud sync off.
	noSound = "EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=$1 AND p.purge_staging)"
	// A copy is renewed when it has this age. Its generation is the time it was made.
	renewalOf  = "to_timestamp(NULLIF("
	renewalDue = "::bigint,0)/1000000.0)+interval '" + hiddenCopyAge + "'"
	// deletedBy is the time now if the owner has deleted one of these conversations of $1, or NULL.
	deletedBy = `(SELECT clock_timestamp() FROM hidden_speech_deletions d WHERE d.uid=$1 AND d.conversation_id=ANY(`
)

const hideWordsSQL = `INSERT INTO hidden_speech(uid,chunk_key,session_id,capture_start_s,capture_end_s,received_at,route,object_uri,object_generation,
		metadata,result,hidden_by,hidden_until,sound_due_at,conversations,erase_asked_at,erase_due_at,sure)
	SELECT $1,$2,$3,$4,$5,$6,$7,NULLIF($8,''),NULLIF($9::bigint,0),$10,$11,$12,
		GREATEST(COALESCE($13::timestamptz,clock_timestamp())+interval '` + hiddenTerm + `',clock_timestamp()+interval '` + hiddenLeast + `'),
		CASE WHEN $15 AND ` + noSound + ` THEN clock_timestamp() ELSE ` + renewalOf + `$9` + renewalDue + ` END,$14,asked,asked,$15
	FROM (SELECT ` + deletedBy + `$14::text[]) LIMIT 1)) o(asked)`

// A session that lost its conversation writes to another one. Its hidden words belong to that one too.
const rebindHiddenSQL = `UPDATE hidden_speech SET conversations=array_append(conversations,$3::text),
		erase_asked_at=COALESCE(erase_asked_at,` + deletedBy + `ARRAY[$3]))),erase_due_at=COALESCE(erase_due_at,` + deletedBy + `ARRAY[$3])))
	WHERE uid=$1 AND session_id=$2 AND NOT $3=ANY(conversations)`

// nameHidden adds the conversation that a session writes to now.
func nameHidden(ctx context.Context, tx pgx.Tx, uid, id, conversation string) error {
	there, err := pg.HiddenSpeech(ctx, tx)
	if err != nil || !there {
		return err
	}
	_, err = tx.Exec(ctx, rebindHiddenSQL, uid, id, conversation)
	return err
}

// What this publication hid never belonged to a conversation that refused the rest of it.
const moveHiddenSQL = `UPDATE hidden_speech SET session_id=$3,
		conversations=CASE WHEN hidden_at>=transaction_timestamp() THEN array_remove(conversations,$4::text) ELSE conversations END
	WHERE uid=$1 AND session_id=$2 AND (chunk_key=ANY($5) OR $6 AND hidden_at>=transaction_timestamp())`

// moveHidden lets hidden words follow the rest of their chunks to another session. If nothing is left behind, chunks
// that were hidden whole go with the others.
func moveHidden(ctx context.Context, tx pgx.Tx, row session.Session, to string, moved []session.Chunk, all bool) error {
	if there, err := pg.HiddenSpeech(ctx, tx); err != nil || !there {
		return err
	}
	keys := make([]session.IdempotencyKey, len(moved))
	for i, c := range moved {
		keys[i] = hiddenKey(c)
	}
	tag, err := tx.Exec(ctx, moveHiddenSQL, row.UID, row.ID, to, row.ConversationID, keys, all)
	if err != nil || tag.RowsAffected() == 0 {
		return err
	}
	var conversation string // Or it binds one later, and that names it here (initializeTarget).
	if err = tx.QueryRow(ctx, "SELECT COALESCE(conversation_id,'') FROM sessions WHERE uid=$1 AND session_id=$2", row.UID, to).Scan(&conversation); err != nil || conversation == "" {
		return err
	}
	return nameHidden(ctx, tx, row.UID, to, conversation)
}

// hideChunk moves the words. A chunk that keeps none is as one without speech. It also stops being a phone's retry:
// that one is answered as failed until its words are shown, and the phone would keep its file.
func hideChunk(ctx context.Context, tx pgx.Tx, conversation string, c session.Chunk, words session.DeletedWords, sound session.ObjectRef) error {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return session.ErrInvalid
	}
	conversations := append([]string{}, meta.HiddenFrom...)
	if conversation != "" && !slices.Contains(conversations, conversation) {
		conversations = append(conversations, conversation)
	}
	if _, err := tx.Exec(ctx, hideWordsSQL, c.UID, hiddenKey(c), c.SessionID, c.CaptureStart, c.CaptureEnd, c.ReceivedAt, c.Route, sound.URI, sound.Generation,
		words.Metadata, words.Hidden, words.By, nonzero(words.At), conversations, words.Sure); err != nil {
		return err
	}
	cut, err := json.Marshal(words.ShownWithout)
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `UPDATE session_chunks SET result=$3,metadata=(CASE WHEN $3::jsonb IS NULL THEN metadata-'phone_retry' ELSE metadata END)
			||jsonb_build_object('taken_apart',true,'deleted_time',$4::jsonb)
		WHERE uid=$1 AND chunk_key=$2`, c.UID, c.Key, nullable(words.Shown), cut)
	return err
}

// nothingNew ends a publication whose new words were all hidden. A session that never published is as empty as one
// without speech: discardEmpty closes it.
func nothingNew(ctx context.Context, tx pgx.Tx, row session.Session) error {
	_, err := tx.Exec(ctx, `UPDATE sessions SET revision=CASE WHEN flushed=0 THEN 0 ELSE revision END,
			flushed=CASE WHEN flushed=0 THEN 0 ELSE revision END,dirty_since=NULL
		WHERE uid=$1 AND session_id=$2`, row.UID, row.ID)
	return err
}

// keepsCopies is false for an owner who refuses Go, also while an account waits for its deletion, or turned cloud sync
// off.
const keepsCopies = "NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=h.uid AND " + pg.SessionUploadRefusal + ")"

const dueHiddenSQL = `WITH due AS (
	SELECT uid,chunk_key FROM hidden_speech h WHERE sound_due_at<=statement_timestamp() AND object_uri IS NOT NULL AND erase_asked_at IS NULL
	  AND ` + keepsCopies + `
	ORDER BY sound_due_at LIMIT $1 FOR NO KEY UPDATE SKIP LOCKED
) UPDATE hidden_speech h SET sound_due_at=statement_timestamp()+interval '` + hiddenRetry + `' FROM due
	WHERE h.uid=due.uid AND h.chunk_key=due.chunk_key RETURNING h.uid,h.chunk_key`

// KeepHiddenSound renews the staged audio of hidden words for as long as they are here. The bucket deletes a copy by its
// age, and its rule stays as it is. Nothing is renewed for an owner with E2EE or cloud sync off (sessionprivacy removes
// it), or whose account waits for its deletion. If this stops, the bucket's rule applies again. It returns how many
// copies were renewed and how many were already gone.
func (s *Store) KeepHiddenSound(ctx context.Context) (renewed, lost int, err error) {
	if there, tableErr := pg.HiddenSpeech(ctx, s.pool); tableErr != nil || !there {
		return 0, 0, tableErr
	}
	rows, err := s.pool.Query(ctx, dueHiddenSQL, hiddenRows)
	if err != nil {
		return 0, 0, err
	}
	type due struct {
		UID string
		Key session.IdempotencyKey
	}
	found, err := pgx.CollectRows(rows, pgx.RowToStructByPos[due])
	if err != nil {
		return 0, 0, err
	}
	var failed error // One copy that the bucket refuses does not stop the others.
	for _, d := range found {
		if ctx.Err() != nil {
			return renewed, lost, errors.Join(failed, ctx.Err())
		}
		scopeErr := s.queue.Tenant(ctx, d.UID, func(sc *queue.Scope) error {
			kept, gone, renewErr := s.renewHidden(ctx, sc.Admitting(), d.Key)
			renewed, lost = renewed+kept, lost+gone
			return renewErr
		})
		if !errors.Is(scopeErr, queue.ErrErased) {
			failed = errors.Join(failed, scopeErr)
		}
	}
	return renewed, lost, failed
}

// renewHidden renews one copy. The bucket changes before the row does. If the row's change is lost, the next look
// finds the new copy under the same name.
func (s *Store) renewHidden(ctx context.Context, a queue.Admitting, key session.IdempotencyKey) (renewed, lost int, err error) {
	ctx, cancel := context.WithTimeout(ctx, hiddenRenewTime)
	defer cancel()
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return 0, 0, err
	}
	defer rollbackSession(ctx, tx, &err)
	// An erasure takes this lock alone. It must not list the owner's copies while one is being replaced.
	if _, err = tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", a.Tenant()); err != nil {
		return 0, 0, err
	}
	var old session.ObjectRef
	err = tx.QueryRow(ctx, `SELECT object_uri,object_generation FROM hidden_speech h
		WHERE uid=$1 AND chunk_key=$2 AND object_uri IS NOT NULL AND erase_asked_at IS NULL AND `+keepsCopies+` FOR NO KEY UPDATE`,
		a.Tenant(), key).Scan(&old.URI, &old.Generation)
	if errors.Is(err, pgx.ErrNoRows) {
		return 0, 0, nil
	}
	if err != nil {
		return 0, 0, err
	}
	now, err := s.HiddenSound.Renew(ctx, a, key, old)
	if err != nil {
		return 0, 0, err
	}
	if _, err = tx.Exec(ctx, renewedSQL, a.Tenant(), key, now.URI, now.Generation); err != nil {
		return 0, 0, err
	}
	if err = tx.Commit(ctx); err != nil {
		return 0, 0, err
	}
	if now.Generation == 0 {
		return 0, 1, nil
	}
	return 1, 0, nil
}

// A copy under a hold stays as old as it is.
const renewedSQL = `UPDATE hidden_speech SET object_uri=NULLIF($3,''),object_generation=NULLIF($4::bigint,0),
		sound_due_at=GREATEST(` + renewalOf + `$4` + renewalDue + `,CASE WHEN $4>0 THEN clock_timestamp()+interval '` + hiddenRetry + `' END)
	WHERE uid=$1 AND chunk_key=$2`
