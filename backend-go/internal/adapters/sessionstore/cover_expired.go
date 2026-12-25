package sessionstore

import (
	"context"
	"slices"
	"sort"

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

// givenBack is a chunk set aside as already recorded that an operator wants after all.
const givenBack = `COALESCE((c.metadata->>'already_recorded')::float8=0,false)`

// copyGone marks a chunk whose stored copy the bucket no longer has. A copy that was
// deleted never comes back at its generation, and a new upload names another one.
const copyGone = `COALESCE((c.metadata->>'copy_gone')::bigint=c.object_generation,false)`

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
 SELECT c.chunk_key,c.object_uri,c.object_generation,` + oldCopy + ` AS old,c.capture_start_s,c.capture_end_s,` + chunkSource + `,COALESCE(c.metadata->>'client_device_id',''),` + givenBack +
	ownerCoverable + ` AND c.state='failed' AND c.chunk_key=ANY(ARRAY(SELECT chunk_key FROM stored))
 ORDER BY old,CASE WHEN ` + oldCopy + ` THEN ` + copyWritten + ` END DESC,c.capture_start_s,c.chunk_key`

// oldBehindSQL counts the old expired chunks that expiredSQL leaves out.
const oldBehindSQL = `SELECT greatest(count(*)-$2,0)` + oldExpired

// unprovenSQL counts the older chunks that no call opens because nothing shows that they are
// nowhere else. Nobody asks the bucket for them, so the copy of an old one may be gone.
const unprovenSQL = `WITH ` + ownerSeal + ` SELECT count(*)` + ownerChunks + expiredHold + ` AND NOT ` + copyGone + `
 AND ` + sameOwnerPrivacy + ` AND NOT ` + erasedTime + ` AND ` + olderAudio + ` AND ` + unproven + ` AND ` + openable

// transcribedSQL lists the time the owner's other audio covers for each source and
// device, merged and in order: what is transcribed, silent or still going to be. A
// phone and a pendant, or two phones, may record the same time in different rooms, and
// neither replaces the other.
const transcribedSQL = `SELECT o.source,o.device,lower(r)::float8,upper(r)::float8 FROM (
 SELECT ` + chunkSource + ` AS source,COALESCE(c.metadata->>'client_device_id','') AS device,range_agg(numrange(capture_start_s::numeric,capture_end_s::numeric)) AS spans
 FROM session_chunks c WHERE uid=$1 AND state<>'failed' AND capture_end_s>capture_start_s GROUP BY 1,2) o, unnest(o.spans) r ORDER BY 1,2,3`

// An expired chunk counts as a recording the phone cut differently and sent again
// once other audio covers more than sentAgainShare of it, or more than
// sentAgainSeconds: a tenth of a long chunk is minutes transcribed and charged twice.
// Neighbouring chunks overlap by a second at most, with rare exceptions.
const (
	sentAgainShare   = 0.1
	sentAgainSeconds = 2.0
)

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
	// gone have no copy to open: deleted, about to be, or under a hold that is not ours.
	// missing of them have none at all.
	gone, missing []session.Chunk
	// again are covered by the owner's other audio and were not looked up.
	again []session.Chunk
	// waiting were left for the next call. unread were not considered and no call is asked for them.
	waiting, unread int64
	unproven        int64 // of older audio, not looked up (unprovenSQL)
}

// expiredCopies looks up the stored copies of the owner's expired chunks. A row can
// name a copy that is gone: a new upload replaced it and was then refused, or the
// bucket deleted it. An old copy counts only under our hold, which the bucket's age
// rule skips; under another hold a copy of any age stays closed. Chunks that were sent
// again are not looked up. It stops after the first batch that found a copy, so missing
// ones never hide the rest.
func (s *Store) expiredCopies(ctx context.Context, a queue.Admitting, older bool) (expiredCopies, error) {
	out := expiredCopies{older: older, found: make(map[stagedCopy]bool), old: make(map[session.IdempotencyKey]bool)}
	done, err := otherAudio(ctx, s.pool, a.Tenant())
	if err != nil {
		return out, err
	}
	rows, err := s.pool.Query(ctx, expiredSQL, a.Tenant(), oldChecks, older)
	if err != nil {
		return out, err
	}
	var chunks []session.Chunk
	var c session.Chunk
	var aged, wanted bool
	var by capture
	var at span
	if _, err = pgx.ForEachRow(rows, []any{&c.Key, &c.Object.URI, &c.Object.Generation, &aged, &at.start, &at.end, &by.source, &by.device, &wanted}, func() error {
		out.old[c.Key] = aged
		if !wanted && at.sentAgain(done.of(by), 0) {
			out.again = append(out.again, c)
		} else {
			chunks = append(chunks, c)
		}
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
	if older {
		if err := s.pool.QueryRow(ctx, unprovenSQL, a.Tenant()).Scan(&out.unproven); err != nil {
			return out, err
		}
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
		case !stored[i].Found:
			out.missing = append(out.missing, c)
		}
		out.gone = append(out.gone, c)
	}
	return nil
}

// recordedAgain compares the chunks that were sent again with the owner's conversations,
// so that one whose words are there is set aside like any other. The rest stay closed, and
// would take their share of every call's reads, so only a call with nothing else to do compares them.
func (s *Store) recordedAgain(ctx context.Context, a queue.Admitting, copies *expiredCopies) (map[session.IdempotencyKey]float64, error) {
	keys := make([]string, len(copies.again))
	for i, c := range copies.again {
		keys[i] = string(c.Key)
	}
	recorded, err := s.recordedSeconds(ctx, a, keys)
	if err != nil {
		return nil, err
	}
	var repeats, rest []session.Chunk
	for _, c := range copies.again {
		seconds, read := recorded[c.Key]
		switch {
		case seconds > 0 && len(repeats) < copyChecks:
			repeats = append(repeats, c)
		case seconds > 0:
			copies.waiting++
		default:
			rest = append(rest, c)
			if !read {
				copies.unread++
			}
		}
	}
	copies.again = rest
	if len(repeats) == 0 {
		return recorded, nil
	}
	return recorded, s.lookUp(ctx, a, repeats, copies)
}

// markGone lets the next call start behind the missing copies when this one could not
// consider everything.
func (e expiredCopies) markGone(ctx context.Context, tx pgx.Tx, uid string) error {
	if len(e.missing) == 0 || e.waiting+e.unread == 0 {
		return nil
	}
	keys, generations := make([]string, len(e.missing)), make([]int64, len(e.missing))
	for i, c := range e.missing {
		keys[i], generations[i] = string(c.Key), c.Object.Generation
	}
	_, err := tx.Exec(ctx, markGoneSQL, uid, keys, generations)
	return err
}

// covered is how much of c is in done, which is merged and in order, or before
// picked, the end of the chunks picked so far. They start no later than c does.
func (c span) covered(done []span, picked float64) float64 {
	from := min(max(c.start, picked), c.end)
	total := from - c.start
	first := sort.Search(len(done), func(i int) bool { return done[i].end > from })
	for _, d := range done[first:] {
		if d.start >= c.end {
			break
		}
		total += min(d.end, c.end) - max(d.start, from)
	}
	return total
}

func (c span) sentAgain(done []span, picked float64) bool {
	return c.covered(done, picked) > min(sentAgainShare*(c.end-c.start), sentAgainSeconds)
}

// mayShare says that two recordings can be of the same sound: one source, and one device
// as far as both are known.
func (by capture) mayShare(other capture) bool {
	return by.source == other.source && (by.device == other.device || by.device == "" || other.device == "")
}

// pickedUntil is the end of the picked chunks that by may share.
func pickedUntil(picked map[capture]float64, by capture) (end float64) {
	for other, until := range picked {
		if by.mayShare(other) {
			end = max(end, until)
		}
	}
	return end
}

// heard is the time the owner's other audio covers, by what recorded it.
type heard struct{ spans, shared map[capture][]span }

// of is the time covered by audio that by may share.
func (h heard) of(by capture) []span {
	spans, known := h.shared[by]
	if !known {
		for other, more := range h.spans {
			if by.mayShare(other) {
				spans = append(spans, more...)
			}
		}
		spans = disjoint(spans)
		h.shared[by] = spans
	}
	return spans
}

func otherAudio(ctx context.Context, db interface {
	Query(context.Context, string, ...any) (pgx.Rows, error)
}, uid string) (heard, error) {
	out := heard{make(map[capture][]span), make(map[capture][]span)}
	rows, err := db.Query(ctx, transcribedSQL, uid)
	if err != nil {
		return out, err
	}
	var by capture
	var d span
	_, err = pgx.ForEachRow(rows, []any{&by.source, &by.device, &d.start, &d.end}, func() error {
		out.spans[by] = append(out.spans[by], d)
		return nil
	})
	return out, err
}
