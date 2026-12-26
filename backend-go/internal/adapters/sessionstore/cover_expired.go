package sessionstore

import (
	"context"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	// copyChecks is how many expired chunks' copies one storage call looks up.
	copyChecks = 512
	// callChecks is how many copies one release looks up when it finds none. The route
	// has five seconds. Those that are gone are then marked, so the next call starts
	// behind them.
	callChecks = 4 * copyChecks
	// oldChecks is how many old expired chunks one release considers, latest copy first.
	// Only a hold keeps an old copy, so nearly all of an owner's old rows name one that
	// is gone, and they must cost neither the query nor the bucket more each month.
	oldChecks = 2 * copyChecks
)

// copyWritten is when an expired chunk's stored copy was written. A GCS generation
// is that time: earlier than admission when a copy is reused, later when a new
// upload replaced it.
const copyWritten = `(CASE WHEN c.object_generation>1000000000000000 THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END)`

// oldCopy is a stored copy that only a hold can still keep. copyKept is the one place that knows
// the bucket's age rule.
const oldCopy = `(NOT (` + copyKept + `))`

// guessedTime marks audio whose recording time the phone estimated. Sent again, it
// gets another estimate, so its time cannot show whether it was already transcribed.
const guessedTime = `COALESCE((c.metadata->>'untrusted_capture')::boolean,false)`

// copyGone marks a chunk whose stored copy the bucket no longer has. A copy that was
// deleted never comes back at its generation, and a new upload names another one.
const copyGone = `COALESCE((c.metadata->>'copy_gone')::bigint=c.object_generation,false)`

// Keep a generation under another hold eligible for inspection. Read unexamined
// copies first, then revisit the oldest check. A new generation starts fresh.
const barredAt = `CASE WHEN (c.metadata->>'copy_barred')::bigint=c.object_generation THEN (c.metadata->>'barred_at')::numeric END`

const reviewableExpired = `(` + expiredHold + ` AND ` + sameOwnerPrivacy + ` AND NOT ` + olderAudio + ` AND NOT ` + copyGone + ` AND ` + openable + `)`

// Count time matches separately from rows that an ordinary payment cannot reopen.
const closedSQL = `WITH ` + ownerSeal + ` SELECT
 count(*) FILTER (WHERE ` + expiredHold + ` AND NOT ` + olderAudio + ` AND NOT ` + copyGone + ` AND ` + erasedTime + `),
 count(*) FILTER (WHERE ` + setAside + ` OR ` + olderAudio + ` OR ` + copyGone + `)` +
	ownerChunks + `(` + expiredHold + ` OR ` + setAside + `) AND ` + sameOwnerPrivacy + ` AND ` + openable

const markBarredSQL = `UPDATE session_chunks c SET metadata=COALESCE(c.metadata,'{}'::jsonb)||
 jsonb_build_object('copy_barred',r.generation,'barred_at',extract(epoch from statement_timestamp()))
 FROM unnest($2::text[],$3::bigint[]) AS r(chunk_key,generation)
 WHERE c.uid=$1 AND c.chunk_key=r.chunk_key AND c.object_generation=r.generation AND c.state='failed'`

const markGoneSQL = `UPDATE session_chunks c SET metadata=COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('copy_gone',r.generation)
 FROM unnest($2::text[],$3::bigint[]) AS r(chunk_key,generation)
 WHERE c.uid=$1 AND c.chunk_key=r.chunk_key AND c.object_generation=r.generation AND c.state='failed'`

const oldExpired = ` FROM session_chunks c WHERE c.uid=$1 AND $3::bool AND ` + expiredHold + ` AND ` + oldCopy + ` AND NOT ` + guessedTime + ` AND NOT ` + copyGone

// expiredSQL lists the owner's expired chunks whose copy may still be read: every one
// with a recent copy, oldest first, then the latest $2 old ones. An old copy counts
// only with a time that shows whether it was sent again. The rows are chosen before
// the fences, which cost the most.
const expiredSQL = `WITH ` + ownerSeal + `, stored AS MATERIALIZED (
 (SELECT c.chunk_key FROM session_chunks c WHERE c.uid=$1 AND ` + expiredHold + ` AND NOT ` + oldCopy + ` AND NOT ` + copyGone + `)
 UNION ALL (SELECT c.chunk_key` + oldExpired + `
  ORDER BY ` + copyWritten + ` DESC,c.chunk_key LIMIT $2))
 SELECT c.chunk_key,c.object_uri,c.object_generation,` + oldCopy + ` AS old,` + barredAt + ` IS NULL` +
	ownerCoverable + ` AND c.state='failed' AND c.chunk_key=ANY(ARRAY(SELECT chunk_key FROM stored))
 ORDER BY old,` + barredAt + ` NULLS FIRST,CASE WHEN ` + oldCopy + ` THEN ` + copyWritten + ` END DESC,c.capture_start_s,c.chunk_key`

// oldBehindSQL counts the old expired chunks that expiredSQL leaves out.
const oldBehindSQL = `SELECT greatest(count(*)-$2,0)` + oldExpired

// unprovenSQL counts the older chunks that no call opens because nothing shows that they are
// nowhere else, and how many of them a deletion keeps closed. Nobody asks the bucket for them, so the copy of an old one may be gone. It walks
// the owner's chunks once more, so only a dry run pays for it.
const unprovenSQL = `WITH ` + ownerSeal + ` SELECT count(*),count(*) FILTER (WHERE ` + erasedSince + `)` + ownerChunks + expiredHold + ` AND NOT ` + copyGone + `
 AND ` + sameOwnerPrivacy + ` AND NOT ` + erasedTime + ` AND ` + olderAudio + ` AND ` + unproven + ` AND ` + openable

// stagedCopy names one stored copy of a chunk's audio.
type stagedCopy struct {
	key        session.IdempotencyKey
	generation int64
}

// expiredCopies is what a release learned about the owner's expired chunks before it
// took any lock.
type expiredCopies struct {
	older bool // the call asked for older audio
	found map[stagedCopy]bool
	keys  []string // of the found copies
	old   map[session.IdempotencyKey]bool
	// gone have no copy to open: deleted, about to be, or past the safe age.
	// missing of them have none at all.
	gone, missing, barred []session.Chunk
	retry                 bool
	// waiting were left for the next call. unread were not considered and no call is asked for them.
	waiting, unread int64
}

// expiredCopies looks up the stored copies of the owner's expired chunks. A row can
// name a copy that is gone: a new upload replaced it and was then refused, or the
// bucket deleted it. An old copy counts only under our hold, which the bucket's age
// rule skips; under another hold a copy of any age stays closed.
// It stops after the first batch that found a copy, so missing
// ones never hide the rest.
func (s *Store) expiredCopies(ctx context.Context, a queue.Admitting, older bool) (expiredCopies, error) {
	out := expiredCopies{older: older, found: make(map[stagedCopy]bool), old: make(map[session.IdempotencyKey]bool)}
	rows, err := s.pool.Query(ctx, expiredSQL, a.Tenant(), oldChecks, older)
	if err != nil {
		return out, err
	}
	var chunks []session.Chunk
	var c session.Chunk
	var aged, unchecked bool
	var fresh int
	if _, err = pgx.ForEachRow(rows, []any{&c.Key, &c.Object.URI, &c.Object.Generation, &aged, &unchecked}, func() error {
		if unchecked && !aged {
			fresh++
		}
		out.old[c.Key] = aged
		chunks = append(chunks, c)
		return nil
	}); err != nil {
		return out, err
	}
	out.waiting = int64(len(chunks))
	for batch := range slices.Chunk(chunks[:min(len(chunks), callChecks)], copyChecks) {
		if err := s.lookUp(ctx, a, batch, &out); err != nil {
			return out, err
		}
		out.waiting -= int64(len(batch))
		if len(out.keys) > 0 {
			break
		}
	}
	out.retry = fresh > callChecks && len(out.keys) == 0
	if !older {
		return out, nil
	}
	return out, s.pool.QueryRow(ctx, oldBehindSQL, a.Tenant(), oldChecks, older).Scan(&out.unread)
}

// lookUp asks the bucket for one batch of copies.
func (s *Store) lookUp(ctx context.Context, a queue.Admitting, batch []session.Chunk, out *expiredCopies) error {
	stored, err := s.Copies.Stored(ctx, a, batch)
	if err != nil {
		return err
	}
	for i, c := range batch {
		switch {
		case stored[i].Found && !stored[i].Barred && (stored[i].Held || !out.old[c.Key]):
			out.found[stagedCopy{c.Key, c.Object.Generation}] = true
			out.keys = append(out.keys, string(c.Key))
			continue
		case stored[i].Found && stored[i].Barred:
			out.barred = append(out.barred, c)
			continue
		case !stored[i].Found:
			out.missing = append(out.missing, c)
		}
		out.gone = append(out.gone, c)
	}
	return nil
}

// markGone lets the next call start behind the missing copies when this one could not
// consider everything.
func (e expiredCopies) markGone(ctx context.Context, tx pgx.Tx, uid string) error {
	if len(e.barred) > 0 {
		if err := markCopies(ctx, tx, uid, markBarredSQL, e.barred); err != nil {
			return err
		}
	}
	if len(e.missing) == 0 || e.waiting+e.unread == 0 {
		return nil
	}
	return markCopies(ctx, tx, uid, markGoneSQL, e.missing)
}

func markCopies(ctx context.Context, tx pgx.Tx, uid, query string, chunks []session.Chunk) error {
	keys, generations := make([]string, len(chunks)), make([]int64, len(chunks))
	for i, c := range chunks {
		keys[i], generations[i] = string(c.Key), c.Object.Generation
	}
	_, err := tx.Exec(ctx, query, uid, keys, generations)
	return err
}
