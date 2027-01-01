package sessionstore

import (
	"cmp"
	"context"
	"math"
	"slices"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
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
	// crowdedReads bounds the full look that only the overdue pass takes, for an account whose
	// thousands of empty rows fill recordedReads before the lookup reaches its file.
	crowdedReads = 5000
	// lateSound is how far past its stored sound an open recording may already reach. Counting a file
	// whose original is still being stored would charge it twice, and waiting only delays the count,
	// so this is generous. Many quiet recordings never close, and must not hold files for longer.
	lateSound = 3600.0
	// longestRecording is how long before a chunk a conversation that reaches it may start.
	longestRecording = 12 * 3600.0
	// A chunk is a repeat when more than a tenth of it, or two seconds, is there already.
	repeatShare, repeatSeconds = 0.1, 2.0
	// Audio that no conversation has must not wait for long: the bucket deletes it. A chunk
	// with more of it than this, or than of the repeat, is released whole.
	newSeconds = 10.0
)

type span struct{ start, end float64 }

// recordingLook is one read of an owner's conversations: how many it may read, and what it found.
type recordingLook struct {
	onDamage     func()
	unknown      map[capture][]span // damaged recording, neither a repeat nor safe to release
	limit, reads int
	audio        map[capture][]span // has its words
	waiting      map[capture][]span // still waits for its words
	complete     span               // range of conversation start times read in full
	newest       bool               // the Process button spends a finite allowance newest first
}

// capture is what recorded the audio. Two phones of one account can record the same minutes in
// different rooms, so only audio of the same device can be a repeat, as assignSamePartition has it.
type capture struct{ source, device string }

// coveredChunk is a held or expired chunk a release may return to work.
type coveredChunk struct {
	key        session.IdempotencyKey
	expired    bool
	canWait    bool
	generation int64
	at         span
	by         capture
	// dated is false for a chunk whose capture time is a guess or whose device ID does not name one
	// phone, which cannot show a repeat, for one that is no phone upload and for one an operator cleared.
	dated bool
	due   bool // A truncated lookup must not make a pending charge final.
}

func (c coveredChunk) seconds() float64 { return c.at.end - c.at.start }

func scanCovered(row pgx.CollectableRow) (c coveredChunk, err error) {
	return c, row.Scan(&c.key, &c.expired, &c.canWait, &c.at.start, &c.at.end, &c.generation, &c.by.source, &c.by.device, &c.dated)
}

// recordedSeconds looks up how many seconds of each chunk a release may return are
// already in the owner's conversations: zero when too few to matter, absent when not
// looked up. It runs before the release takes a lock.
func (s *Store) recordedSeconds(ctx context.Context, a queue.Admitting, copies checkedCopies, look *recordingLook, due ...dueFile) (map[session.IdempotencyKey]float64, error) {
	rows, err := s.pool.Query(ctx, coveredSQL, a.Tenant(), s.locked.From, s.locked.Until)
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
	if look.newest {
		slices.Reverse(chunks)
	}
	return s.compareRecordings(ctx, a, chunks, copies, look)
}

func (s *Store) compareRecordings(ctx context.Context, a queue.Admitting, chunks []coveredChunk, copies checkedCopies, look *recordingLook) (map[session.IdempotencyKey]float64, error) {
	// Locked audio waits for a call that has nothing else, so that it takes no reads from the rest.
	if slices.ContainsFunc(chunks, func(c coveredChunk) bool { return !c.canWait && copies.available(c) }) {
		chunks = slices.DeleteFunc(chunks, func(c coveredChunk) bool { return c.canWait })
	}
	// Recordings can be months apart, so read only around the chunks in release order.
	var around []span
	for _, c := range chunks {
		if c.dated && copies.available(c) {
			around = append(around, span{c.at.start - longestRecording, c.at.end})
		}
	}
	if err := s.readRecordings(ctx, a, around, copies == nil, look); err != nil {
		return nil, err
	}
	out := make(map[session.IdempotencyKey]float64, len(chunks))
	compared := false
	for _, c := range chunks {
		switch {
		case !copies.available(c):
		case !c.dated:
			out[c.key] = 0
		case overlaps(c.at, look.unknown[c.by]):
			continue
		// The first goes by what was read, or one crowded half day would block the rest.
		case look.complete.start <= c.at.start-longestRecording && c.at.end <= look.complete.end || (!compared && !c.due):
			repeat := repeated(c.at, look.audio[c.by])
			if c.due && repeat == 0 && overlaps(c.at, look.waiting[c.by]) {
				continue // The recording may yet turn out to have this audio.
			}
			out[c.key], compared = repeat, true
		}
	}
	return out, nil
}

// Only automatic releases and usage share the limit. An explicit covered
// release supplies its own checked copies, even when empty. A button press also supplies an empty set.
func (s *Store) readRecordings(ctx context.Context, a queue.Admitting, around []span, automatic bool, look *recordingLook) error {
	if len(around) == 0 {
		return nil
	}
	if automatic {
		if err := s.takeRecordingRead(ctx, a.Tenant()); err != nil {
			return err
		}
	}
	look.onDamage = s.ObserveDamage
	return s.Plans.recordedAudio(ctx, a, disjoint(around), look)
}

// recordedAudio reads the audio in the owner's conversations over the windows, by
// what recorded it. Read the windows and their rows in the same order as the release.
func (p *PlanReader) recordedAudio(ctx context.Context, a queue.Admitting, windows []span, look *recordingLook) error {
	if look.newest {
		slices.Reverse(windows)
	}
	err := p.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		look.unknown = nil
		look.audio, look.waiting = map[capture][]span{}, map[capture][]span{}
		look.complete, look.reads = span{math.Inf(-1), math.Inf(1)}, 0
		for i, w := range windows {
			if i == recordedWindows {
				look.stopAt(w)
				return nil
			}
			if err := tx.StreamChildren(docstore.Stream{
				Collection: "conversations",
				Fields: []string{"started_at", "source", "client_device_id", "has_content", "record_sealed_at", "record_units_landed_seal_at",
					"sync_merged_from", "smart_merge", "external_data.merge_metadata", "audio_files", "record_audio_closed",
					"record_upload_sessions", "record_upload_failed", "record_audio_partial", "record_transcription_empty",
					"retained_without_transcription_at", "status", "deleted", "discarded", "record_lane_owner", "finished_at",
					"server_batch_audio_received", "server_batch_audio_closed", "server_batch_audio_end", "v3_derived"},
				Filters: []docstore.Filter{{Field: "started_at", Operator: ">=", Value: moment(w.start)}, {Field: "started_at", Operator: "<=", Value: moment(w.end)}},
				Orders:  []docstore.ScanOrder{{Field: "started_at", Descending: look.newest}},
			}, look.record); err != nil || look.reads > look.limit {
				return err
			}
		}
		return nil
	})
	for by, spans := range look.audio {
		look.audio[by] = disjoint(spans)
	}
	return err
}

func (look *recordingLook) stopAt(unread span) {
	if look.newest {
		look.complete.start = math.Nextafter(unread.end, math.Inf(1))
	} else {
		look.complete.end = unread.start
	}
}

func (look *recordingLook) record(row docstore.ScanRow) (bool, error) {
	if look.reads++; look.reads > look.limit {
		at := as[time.Time](row.Fields["started_at"]).Sub(time.Unix(0, 0)).Seconds()
		look.stopAt(span{at, at})
		return true, nil
	}
	if err := audiospans.Expand(row.Fields, look.onDamage); err != nil {
		if row.Fields["v3_derived"] == true {
			return false, nil
		}
		at := damagedRecordingSpan(row)
		if look.unknown == nil {
			look.unknown = map[capture][]span{}
		}
		by := recordedBy(row)
		look.unknown[by] = append(look.unknown[by], at)
		return false, nil
	}
	by, spans := conversationAudio(row)
	look.audio[by] = append(look.audio[by], spans...)
	if open, ok := waitingAudio(row); ok {
		look.waiting[recordedBy(row)] = append(look.waiting[recordedBy(row)], open)
	}
	return false, nil
}

func damagedRecordingSpan(row docstore.ScanRow) span {
	start, _ := epoch(row.Fields["started_at"])
	finish, _ := epoch(row.Fields["finished_at"])
	last, _ := epoch(row.Fields["server_batch_audio_end"])
	end := max(finish, last)
	if end <= start {
		end = start + longestRecording
	}
	// A close can precede stored sound. Allow a minute per key and keep any longer
	// projected file extent. Without keys the hold still belongs to this row alone.
	for _, raw := range as[[]any](row.Fields["audio_files"]) {
		file := as[map[string]any](raw)
		first, hasFirst := epoch(file["started_at"])
		hasKey := false
		for _, stamp := range as[[]any](file["chunk_timestamps"]) {
			if at, ok := epoch(stamp); ok && at > 0 && !math.IsInf(at, 0) {
				hasKey = true
				start, end = min(start, at), max(end, at+60)
				if !hasFirst || at < first {
					first, hasFirst = at, true
				}
			}
		}
		if duration, ok := epoch(file["duration"]); hasFirst && ok && duration > 0 && !math.IsInf(duration, 0) {
			start, end = min(start, first), max(end, first+duration)
		} else if !hasKey && finish > 0 {
			end = max(end, finish+60)
		}
	}
	return span{start, end}
}

func recordedBy(row docstore.ScanRow) capture {
	return capture{cmp.Or(as[string](row.Fields["source"]), "omi"), as[string](row.Fields["client_device_id"])}
}

// waitingAudio is where a recording that received sound can still get words. A row that never
// received any, as a failed split leaves, waits for nothing. An open recording may have sound that
// is not stored yet, so it reaches lateSound past what is.
func waitingAudio(row docstore.ScanRow) (span, bool) {
	f := row.Fields
	_, retained := f["retained_without_transcription_at"]
	if f["deleted"] == true || f["discarded"] == true || f["record_upload_failed"] == true || f["record_transcription_empty"] != nil || retained || !hasSound(f) {
		return span{}, false
	}
	sealed, _ := epoch(f["record_sealed_at"])
	landed, _ := epoch(f["record_units_landed_seal_at"])
	batch := strings.HasPrefix(as[string](f["record_lane_owner"]), "batch_")
	// Late sound reopens a sealed recording and leaves its seals as they were.
	open := f["record_audio_closed"] == false || (f["record_audio_closed"] != true && f["status"] != "completed")
	switch {
	case !batch && f["status"] == "completed":
		return span{}, false // Live words are in the row by the time it completes.
	case !open && sealed > 0 && landed == sealed && len(as[map[string]any](f["record_upload_sessions"])) == 0:
		return span{}, false
	}
	start, ok := epoch(f["started_at"])
	if !ok {
		return span{}, false
	}
	finished, _ := epoch(f["finished_at"])
	last, _ := epoch(f["server_batch_audio_end"])
	at := span{start, max(start, finished, last)}
	if open {
		at.end += lateSound
	}
	return at, true
}

// hasSound reports any sign of stored sound. A recording made from uploads has no live flag, so a
// seal counts too, unless the live archive closed without receiving any.
func hasSound(f map[string]any) bool {
	sealed, _ := epoch(f["record_sealed_at"])
	empty := f["server_batch_audio_closed"] == true && f["server_batch_audio_received"] == false
	return f["server_batch_audio_received"] == true || (sealed > 0 && !empty) || len(as[[]any](f["audio_files"])) > 0 || len(as[map[string]any](f["record_upload_sessions"])) > 0
}

func overlaps(at span, spans []span) bool {
	return slices.ContainsFunc(spans, func(s span) bool { return s.start < at.end && at.start < s.end })
}

// conversationAudio is the exact audio whose words a live recording has, also once it is
// deleted or merged into another. Stored audio is no proof of words: a unit can wait for
// allowance while its recording already counts as having content. The proof is that every
// unit of the last seal landed with words, as units_landed in capture_end.py reads it, and
// that no audio came after that seal, as seal_barrier does. A row that is kept without its words
// takes late audio without reopening, so its seal proves nothing. A merged survivor, as _merged in
// go_session_audio.py reads it, also lists audio of others that its own proof says nothing about.
func conversationAudio(row docstore.ScanRow) (by capture, spans []span) {
	f := row.Fields
	sealed, _ := epoch(f["record_sealed_at"])
	landed, _ := epoch(f["record_units_landed_seal_at"])
	if sealed <= 0 || landed != sealed || f["has_content"] != true {
		return capture{}, nil
	}
	donors, list := f["sync_merged_from"].([]any)
	if f["smart_merge"] != nil || len(donors) > 0 || (f["sync_merged_from"] != nil && !list) || as[map[string]any](f["external_data"])["merge_metadata"] != nil {
		return capture{}, nil
	}
	_, retained := f["retained_without_transcription_at"]
	if f["record_audio_closed"] != true || f["record_upload_failed"] == true || f["record_audio_partial"] == true ||
		len(as[map[string]any](f["record_upload_sessions"])) > 0 || f["record_transcription_empty"] != nil || retained {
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
	return recordedBy(row), spans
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
