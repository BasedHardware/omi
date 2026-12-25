package sessionstore

import (
	"cmp"
	"context"
	"math"
	"path"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A held chunk can carry seconds the owner's conversations already have: the app
// streamed them live and sent the same audio again as a file. Transcribing it writes
// the same words into a second conversation and can charge them twice, so a covered
// release sets it aside. already_recorded is how many of its seconds were there.
// Zero is an operator's answer that the chunk is wanted after all: it is not checked again.
const alreadyRecorded = `COALESCE((c.metadata->>'already_recorded')::float8>0,false)`

// setAside is a repeat that a release closed. Its upload reads as held, not failed, so
// the phone keeps its copy and does not send it again.
const setAside = `(c.state='failed' AND ` + alreadyRecorded + `)`

// setAsideSQL settles repeats as an ended hold does, so that nothing waits for them.
// Unlike an ended hold they stay closed.
const setAsideSQL = `UPDATE session_chunks c SET state='failed',settled_at=COALESCE(c.settled_at,statement_timestamp()),
 allowance_deadline=LEAST(c.allowance_deadline,statement_timestamp()),
 metadata=COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('already_recorded',r.seconds)
 FROM unnest($2::text[],$3::float8[]) AS r(chunk_key,seconds)
 WHERE c.uid=$1 AND c.chunk_key=r.chunk_key AND c.state IN ('pending','failed')`

const (
	// recordedReads bounds the conversations one release reads. The heaviest accounts
	// have hundreds a day, and the route has five seconds.
	recordedReads = 800
	// longestRecording is how long before a chunk a conversation that reaches it may start.
	longestRecording = 12 * 3600.0
	// A chunk is a repeat when more than a tenth of it, or two seconds, is there already.
	repeatShare, repeatSeconds = 0.1, 2.0
)

type span struct{ start, end float64 }

// coveredChunk is a held or expired chunk a release may return to work.
type coveredChunk struct {
	key        session.IdempotencyKey
	expired    bool
	generation int64
	at         span
	source     string
	// dated is false for a chunk whose capture time is a guess, which cannot show a
	// repeat, for one that is not a phone upload and for one an operator cleared.
	dated bool
}

func (c coveredChunk) seconds() float64 { return c.at.end - c.at.start }

func scanCovered(row pgx.CollectableRow) (c coveredChunk, err error) {
	return c, row.Scan(&c.key, &c.expired, &c.at.start, &c.at.end, &c.generation, &c.source, &c.dated)
}

// recordedSeconds looks up how many seconds of each chunk a release may return are
// already in the owner's conversations: zero when too few to matter, absent when not
// looked up. It runs before the release takes a lock.
func (s *Store) recordedSeconds(ctx context.Context, a queue.Admitting, copies map[stagedCopy]bool) (map[session.IdempotencyKey]float64, error) {
	rows, err := s.pool.Query(ctx, coveredSQL, a.Tenant())
	if err != nil {
		return nil, err
	}
	chunks, err := pgx.CollectRows(rows, scanCovered)
	if err != nil {
		return nil, err
	}
	// Recordings can be months apart, so read only around the chunks, oldest first.
	var around []span
	for _, c := range chunks {
		if c.dated && (!c.expired || copies[stagedCopy{c.key, c.generation}]) {
			around = append(around, span{c.at.start - longestRecording, c.at.end})
		}
	}
	audio, through, err := s.Plans.recordedAudio(ctx, a, disjoint(around))
	if err != nil {
		return nil, err
	}
	out := make(map[session.IdempotencyKey]float64, len(chunks))
	for _, c := range chunks {
		if !c.dated {
			out[c.key] = 0
		} else if c.at.end <= through {
			out[c.key] = repeated(c.at, audio[c.source])
		}
	}
	return out, nil
}

// recordedAudio reads the audio in the owner's conversations over the windows, by
// source. It is complete up to through; what is later waits for the next call.
func (p *PlanReader) recordedAudio(ctx context.Context, a queue.Admitting, windows []span) (map[string][]span, float64, error) {
	var audio map[string][]span
	var through float64
	err := p.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		audio, through = map[string][]span{}, math.Inf(1)
		reads := 0
		for _, w := range windows {
			if err := tx.StreamChildren(docstore.Stream{
				Collection: "conversations",
				Fields: []string{"started_at", "finished_at", "source", "has_content", "v3_derived", "sync_batch_session_id",
					"has_merged_sources", "external_data.merge_metadata", "audio_files"},
				Filters: []docstore.Filter{{Field: "started_at", Operator: ">=", Value: moment(w.start)}, {Field: "started_at", Operator: "<=", Value: moment(w.end)}},
				Orders:  []docstore.ScanOrder{{Field: "started_at"}},
			}, func(row docstore.ScanRow) (bool, error) {
				if reads++; reads > recordedReads {
					through = as[time.Time](row.Fields["started_at"]).Sub(time.Unix(0, 0)).Seconds()
					return true, nil
				}
				source, spans := conversationAudio(row)
				audio[source] = append(audio[source], spans...)
				return false, nil
			}); err != nil || reads > recordedReads {
				return err
			}
		}
		return nil
	})
	for source, spans := range audio {
		audio[source] = disjoint(spans)
	}
	return audio, through, err
}

// conversationAudio is the audio a conversation holds, whoever wrote it: a deleted or
// merged one still had it. One without exact spans counts from its start to its end.
// Home tiles repeat their recordings, one without content has no words to repeat, and
// Go's own conversation has the chunk's neighbours, not the chunk.
func conversationAudio(row docstore.ScanRow) (source string, spans []span) {
	f := row.Fields
	ours := f["sync_batch_session_id"] == path.Base(row.Path) && f["has_merged_sources"] != true &&
		as[map[string]any](f["external_data"])["merge_metadata"] == nil
	if f["v3_derived"] == true || f["has_content"] == false || ours {
		return "", nil
	}
	for _, file := range as[[]any](f["audio_files"]) {
		for _, held := range as[[]any](as[map[string]any](file)["chunk_spans"]) {
			s := as[map[string]any](held)
			spans = appendSpan(spans, s["start"], s["end"])
		}
	}
	if len(spans) == 0 {
		spans = appendSpan(spans, f["started_at"], f["finished_at"])
	}
	return cmp.Or(as[string](f["source"]), "omi"), spans
}

// as reads a stored field. One of another type reads as missing.
func as[T any](v any) (t T) {
	if typed, ok := v.(T); ok {
		t = typed
	}
	return t
}

func appendSpan(spans []span, start, end any) []span {
	a, started := epoch(start)
	b, ended := epoch(end)
	if !started || !ended || b <= a {
		return spans
	}
	return append(spans, span{a, b})
}

// epoch reads a stored time or number of seconds.
func epoch(v any) (float64, bool) {
	switch v := v.(type) {
	case time.Time:
		return float64(v.UnixMicro()) / 1e6, true
	case float64:
		return v, true
	case int64:
		return float64(v), true
	}
	return 0, false
}

func moment(seconds float64) time.Time { return time.UnixMicro(int64(seconds * 1e6)).UTC() }

// disjoint sorts spans and joins those that touch.
func disjoint(spans []span) []span {
	slices.SortFunc(spans, func(a, b span) int { return cmp.Compare(a.start, b.start) })
	var out []span
	for _, s := range spans {
		if n := len(out); n > 0 && s.start <= out[n-1].end {
			out[n-1].end = max(out[n-1].end, s.end)
		} else {
			out = append(out, s)
		}
	}
	return out
}

// repeated is how much of a chunk the disjoint spans hold, or zero if too little to matter.
func repeated(chunk span, spans []span) (seconds float64) {
	first, _ := slices.BinarySearchFunc(spans, chunk.start, func(s span, at float64) int { return cmp.Compare(s.end, at) })
	for _, s := range spans[first:] {
		if s.start >= chunk.end {
			break
		}
		seconds += min(s.end, chunk.end) - max(s.start, chunk.start)
	}
	if seconds <= min(repeatSeconds, repeatShare*(chunk.end-chunk.start)) {
		return 0
	}
	return seconds
}
