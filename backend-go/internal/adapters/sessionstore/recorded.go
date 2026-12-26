package sessionstore

import (
	"cmp"
	"context"
	"math"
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
// the phone keeps its copy and does not send it again. One that was taken up after all and
// failed is a failure: a release that does not know the key reopens the chunk with it, which
// clears the deadline.
const setAside = `(c.state='failed' AND c.authorized_at IS NULL AND c.allowance_deadline IS NOT NULL AND ` + alreadyRecorded + `)`

// oneIPhone is a chunk whose device ID names one phone. An Android ID is a hash of the firmware label, which
// any phone of that model can share, and an iPhone that was not unlocked yet has the hash of an empty name.
const oneIPhone = `COALESCE(c.metadata->>'client_device_id' ~ '^ios_[0-9a-f]{8}$' AND c.metadata->>'client_device_id'<>'ios_e3b0c442',false)`

// dated is a chunk whose capture time can show a repeat: a phone upload whose time is no guess, whose
// device ID names one phone and that no operator cleared.
const dated = `(c.kind='external_upload' AND ` + oneIPhone + ` AND NOT COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false)
 AND NOT COALESCE(c.metadata ?| ARRAY['already_recorded','journal_generation','journal_content','hold_content'],false))`

// setAsideSQL settles repeats as an ended hold does, so that nothing waits for them.
// Unlike an ended hold they stay closed.
const setAsideSQL = `UPDATE session_chunks c SET state='failed',settled_at=COALESCE(c.settled_at,statement_timestamp()),
 allowance_deadline=LEAST(c.allowance_deadline,statement_timestamp()),
 metadata=COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('already_recorded',r.seconds)
 FROM unnest($2::text[],$3::float8[]) AS r(chunk_key,seconds)
 WHERE c.uid=$1 AND c.chunk_key=r.chunk_key AND c.state IN ('pending','failed')`

const (
	// recordedReads and recordedWindows bound the conversations and the queries of one
	// release. The heaviest accounts have hundreds a day, and the route has five seconds.
	recordedReads, recordedWindows = 800, 40
	// longestRecording is how long before a chunk a conversation that reaches it may start.
	longestRecording = 12 * 3600.0
	// A chunk is a repeat when more than a tenth of it, or two seconds, is there already.
	repeatShare, repeatSeconds = 0.1, 2.0
	// Audio that no conversation has must not wait for long: the bucket deletes it. A chunk
	// with more of it than this, or than of the repeat, is released whole.
	newSeconds = 10.0
	// inUnsealed is the answer for older audio that a conversation stores without proof of its
	// words. It stays closed as it is, so a later release sees when that recording is done.
	inUnsealed = -1.0
)

type span struct{ start, end float64 }

// readUntil is what was read when w is the first that was not: all before it or, newest first, all after it.
func readUntil(w span, newest bool) span {
	if newest {
		return span{w.end, math.Inf(1)}
	}
	return span{math.Inf(-1), w.start}
}

// capture is what recorded the audio. Two phones of one account can record the same minutes in
// different rooms, so only audio of the same device can be a repeat, as assignSamePartition has it.
// unsealed is all audio that the owner's conversations store, with or without its words.
type capture struct {
	source, device string
	unsealed       bool
}

// coveredChunk is a held or expired chunk a release may return to work.
type coveredChunk struct {
	key        session.IdempotencyKey
	expired    bool
	generation int64
	at         span
	by         capture
	// dated is false for a chunk whose capture time is a guess or whose device ID does not name one
	// phone, which cannot show a repeat, for one that is no phone upload and for one an operator cleared.
	dated bool
	due   bool // A truncated lookup must not make a pending charge final.
	// givenBack is a repeat that an operator wants after all.
	givenBack bool
	// older is an expired chunk that only a call that asks for older audio opens.
	older bool
}

func (c coveredChunk) seconds() float64 { return c.at.end - c.at.start }

func scanCovered(row pgx.CollectableRow) (c coveredChunk, err error) {
	return c, row.Scan(&c.key, &c.expired, &c.at.start, &c.at.end, &c.generation, &c.by.source, &c.by.device, &c.dated, &c.givenBack, &c.older)
}

// recordedSeconds looks up how many seconds of each chunk a release may return are
// already in the owner's conversations: zero when too few to matter, absent when not
// looked up, inUnsealed when stored without its words. expired are the expired chunks to look at.
// It runs before the release takes a lock.
func (s *Store) recordedSeconds(ctx context.Context, a queue.Admitting, expired []string) (map[session.IdempotencyKey]float64, error) {
	return s.recordedOf(ctx, a, expired, false, false)
}

// recordedHeld is recordedSeconds for the held chunks and the files whose charge is due, when no call
// asked for a release. It takes the owner's one lookup of the minute (takeRecordingRead).
func (s *Store) recordedHeld(ctx context.Context, a queue.Admitting, due ...dueFile) (map[session.IdempotencyKey]float64, error) {
	return s.recordedOf(ctx, a, nil, false, true, due...)
}

// recordedOf starts with the chunks that the release takes first: the oldest, or the newest.
func (s *Store) recordedOf(ctx context.Context, a queue.Admitting, expired []string, newest, automatic bool, due ...dueFile) (map[session.IdempotencyKey]float64, error) {
	rows, err := s.pool.Query(ctx, coveredSQL, a.Tenant(), expired, true)
	if err != nil {
		return nil, err
	}
	chunks, err := pgx.CollectRows(rows, scanCovered)
	if err != nil {
		return nil, err
	}
	// A repeat can free enough seconds for held audio. Include both sets
	// in one read so the release need not wait another minute.
	for _, d := range due {
		chunks = append(chunks, d.coveredChunk)
	}
	if newest {
		slices.Reverse(chunks)
	}
	return s.compareRecordings(ctx, a, chunks, newest, automatic)
}

func (s *Store) compareRecordings(ctx context.Context, a queue.Admitting, chunks []coveredChunk, newest, automatic bool) (map[session.IdempotencyKey]float64, error) {
	// Recordings can be months apart, so read only around the chunks.
	var around []span
	for _, c := range chunks {
		if c.dated {
			around = append(around, span{c.at.start - longestRecording, c.at.end})
		}
	}
	audio, read, err := s.readRecordings(ctx, a, around, newest, automatic)
	if err != nil {
		return nil, err
	}
	out := make(map[session.IdempotencyKey]float64, len(chunks))
	compared := false
	for _, c := range chunks {
		switch {
		case !c.dated:
			out[c.key] = 0
		// Only ordinary audio can proceed on a partial read of the first window, or one crowded half day would block the rest.
		case read.start <= c.at.start-longestRecording && c.at.end <= read.end || (!compared && !c.due && !c.older):
			out[c.key], compared = repeated(c.at, audio[c.by]), true
			if stored := (capture{c.by.source, c.by.device, true}); c.older && out[c.key] == 0 && repeated(c.at, audio[stored]) > 0 {
				out[c.key] = inUnsealed
			}
		}
	}
	return out, nil
}

// Only automatic releases and usage share the limit, not a release that a call asked for.
func (s *Store) readRecordings(ctx context.Context, a queue.Admitting, around []span, newest, automatic bool) (map[capture][]span, span, error) {
	if len(around) == 0 {
		return map[capture][]span{}, span{}, nil
	}
	if automatic {
		if err := s.takeRecordingRead(ctx, a.Tenant()); err != nil {
			return nil, span{}, err
		}
	}
	return s.Plans.recordedAudio(ctx, a, disjoint(around), newest)
}

// recordedAudio reads the audio in the owner's conversations over the windows, by
// what recorded it, the oldest or the newest windows first. It has every conversation in them that
// started inside read; what is outside waits for the next call.
func (p *PlanReader) recordedAudio(ctx context.Context, a queue.Admitting, windows []span, newest bool) (map[capture][]span, span, error) {
	var audio map[capture][]span
	var read span
	if newest {
		slices.Reverse(windows)
	}
	err := p.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		audio, read = map[capture][]span{}, span{math.Inf(-1), math.Inf(1)}
		reads := 0
		for i, w := range windows {
			if i == recordedWindows {
				read = readUntil(w, newest)
				return nil
			}
			if err := tx.StreamChildren(docstore.Stream{
				Collection: "conversations",
				Fields: []string{"started_at", "source", "client_device_id", "has_content", "record_sealed_at", "record_units_landed_seal_at",
					"sync_merged_from", "smart_merge", "external_data.merge_metadata", "audio_files", "record_audio_closed",
					"record_upload_sessions", "record_upload_failed", "record_audio_partial", "record_transcription_empty",
					"retained_without_transcription_at", "deleted", "discarded", "status"},
				Filters: []docstore.Filter{{Field: "started_at", Operator: ">=", Value: moment(w.start)}, {Field: "started_at", Operator: "<=", Value: moment(w.end)}},
				Orders:  []docstore.ScanOrder{{Field: "started_at", Descending: newest}},
			}, func(row docstore.ScanRow) (bool, error) {
				if reads++; reads > recordedReads {
					started, _ := epoch(row.Fields["started_at"])
					read = readUntil(span{started, started}, newest)
					return true, nil
				}
				by, spans := conversationAudio(row)
				audio[by] = append(audio[by], spans...)
				if !by.unsealed {
					by.unsealed = true
					audio[by] = append(audio[by], spans...)
				}
				return false, nil
			}); err != nil || reads > recordedReads {
				return err
			}
		}
		return nil
	})
	for by, spans := range audio {
		audio[by] = disjoint(spans)
	}
	return audio, read, err
}

// conversationAudio is the exact audio whose words a live recording has, also once it is
// deleted or merged into another. Stored audio is no proof of words: a unit can wait for
// allowance while its recording already counts as having content. The proof is that every
// unit of the last seal landed with words, as units_landed in capture_end.py reads it, and
// that no audio came after that seal, as seal_barrier does. A row that is kept without its words
// takes late audio without reopening, so its seal proves nothing. A merged survivor, as _merged in
// go_session_audio.py reads it, also lists audio of others that its own proof says nothing about.
//
// A recording that was never sealed is unsealed audio, unless the app hides it as discarded or
// failed. One that its owner deleted counts, so that its file does not bring it back.
func conversationAudio(row docstore.ScanRow) (by capture, spans []span) {
	f := row.Fields
	sealed, _ := epoch(f["record_sealed_at"])
	landed, _ := epoch(f["record_units_landed_seal_at"])
	unsealed := sealed <= 0
	if unsealed && f["deleted"] != true && (f["discarded"] == true || f["status"] == "failed") ||
		!unsealed && (landed != sealed || f["has_content"] != true) {
		return capture{}, nil
	}
	donors, list := f["sync_merged_from"].([]any)
	if f["smart_merge"] != nil || len(donors) > 0 || (f["sync_merged_from"] != nil && !list) || as[map[string]any](f["external_data"])["merge_metadata"] != nil {
		return capture{}, nil
	}
	_, retained := f["retained_without_transcription_at"]
	if !unsealed && (f["record_audio_closed"] != true || f["record_upload_failed"] == true || f["record_audio_partial"] == true ||
		len(as[map[string]any](f["record_upload_sessions"])) > 0 || f["record_transcription_empty"] != nil || retained) {
		return capture{}, nil
	}
	for _, file := range as[[]any](f["audio_files"]) {
		for _, held := range as[[]any](as[map[string]any](file)["chunk_spans"]) {
			s := as[map[string]any](held)
			start, started := epoch(s["start"])
			end, ended := epoch(s["end"])
			if started && ended && end > start {
				spans = append(spans, span{start, end})
			}
		}
	}
	return capture{cmp.Or(as[string](f["source"]), "omi"), as[string](f["client_device_id"]), unsealed}, spans
}

// as reads a stored field. One of another type reads as missing.
func as[T any](v any) (t T) {
	if typed, ok := v.(T); ok {
		t = typed
	}
	return t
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

// repeated is how much of a chunk the disjoint spans hold, or zero if that is too little to
// matter or the chunk has too much else.
func repeated(chunk span, spans []span) (seconds float64) {
	first, _ := slices.BinarySearchFunc(spans, chunk.start, func(s span, at float64) int { return cmp.Compare(s.end, at) })
	for _, s := range spans[first:] {
		if s.start >= chunk.end {
			break
		}
		seconds += min(s.end, chunk.end) - max(s.start, chunk.start)
	}
	whole := chunk.end - chunk.start
	if seconds <= min(repeatSeconds, repeatShare*whole) || whole-seconds > min(newSeconds, seconds) {
		return 0
	}
	return seconds
}
