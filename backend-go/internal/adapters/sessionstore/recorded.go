package sessionstore

import (
	"cmp"
	"context"
	"maps"
	"math"
	"slices"
	"strings"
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
)

type span struct{ start, end float64 }

// capture is what recorded the audio. Two phones of one account can record the same minutes in
// different rooms, so only audio of the same device can be a repeat, as assignSamePartition has it.
type capture struct{ source, device string }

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
}

func (c coveredChunk) seconds() float64 { return c.at.end - c.at.start }

func scanCovered(row pgx.CollectableRow) (c coveredChunk, err error) {
	return c, row.Scan(&c.key, &c.expired, &c.at.start, &c.at.end, &c.generation, &c.by.source, &c.by.device, &c.dated)
}

// recordedSeconds looks up how many seconds of each chunk a release may return are
// already in the owner's conversations: zero when too few to matter, absent when not
// looked up. It runs before the release takes a lock.
func (s *Store) recordedSeconds(ctx context.Context, a queue.Admitting, copies map[stagedCopy]bool) (map[session.IdempotencyKey]float64, error) {
	chunks, err := s.coveredChunks(ctx, a.Tenant())
	if err != nil {
		return nil, err
	}
	return s.compareRecordings(ctx, a, chunks, copies)
}

func (s *Store) coveredChunks(ctx context.Context, uid string) ([]coveredChunk, error) {
	rows, err := s.pool.Query(ctx, coveredSQL, uid)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, scanCovered)
}

func (s *Store) compareRecordings(ctx context.Context, a queue.Admitting, chunks []coveredChunk, copies map[stagedCopy]bool) (map[session.IdempotencyKey]float64, error) {
	// Recordings can be months apart, so read only around the chunks, oldest first.
	var around []span
	for _, c := range chunks {
		if c.dated && (!c.expired || copies[stagedCopy{c.key, c.generation}]) {
			around = append(around, span{c.at.start - longestRecording, c.at.end})
		}
	}
	audio, through, err := s.readRecordings(ctx, a, around, copies == nil)
	if err != nil {
		return nil, err
	}
	out := make(map[session.IdempotencyKey]float64, len(chunks))
	compared := false
	for _, c := range chunks {
		switch {
		case c.expired && !copies[stagedCopy{c.key, c.generation}]:
		case !c.dated:
			out[c.key] = 0
		// The oldest goes by what was read, or one crowded half day would block the rest.
		case c.at.end <= through || !compared:
			out[c.key], compared = repeated(c.at, audio[c.by]), true
		}
	}
	return out, nil
}

// Only automatic releases and usage share the limit. An explicit covered
// release supplies its own checked copies, even when empty.
func (s *Store) readRecordings(ctx context.Context, a queue.Admitting, around []span, automatic bool) (map[capture][]span, float64, error) {
	if len(around) == 0 {
		return map[capture][]span{}, 0, nil
	}
	if automatic {
		if _, err := s.takeRecordingRead(ctx, a.Tenant(), false); err != nil {
			return nil, 0, err
		}
	}
	return s.Plans.recordedAudio(ctx, a, disjoint(around))
}

func recordingStream(w span) docstore.Stream {
	return docstore.Stream{
		Collection: "conversations",
		Fields: []string{"started_at", "finished_at", "source", "client_device_id", "has_content", "record_sealed_at", "record_units_landed_seal_at",
			"sync_merged_from", "smart_merge", "external_data.merge_metadata", "audio_files", "record_audio_closed",
			"record_upload_sessions", "record_upload_failed", "record_audio_partial", "record_transcription_empty",
			"retained_without_transcription_at", "record_lane_owner", "recording", "status", "sync_merged_into", "sync_batch_session_id"},
		Filters: []docstore.Filter{{Field: "started_at", Operator: ">=", Value: moment(w.start)}, {Field: "started_at", Operator: "<=", Value: moment(w.end)}},
		Orders:  []docstore.ScanOrder{{Field: "started_at"}},
	}
}

// recordedAudio reads the audio in the owner's conversations over the windows, by
// what recorded it. It is complete up to through; what is later waits for the next call.
func (p *PlanReader) recordedAudio(ctx context.Context, a queue.Admitting, windows []span) (map[capture][]span, float64, error) {
	var audio map[capture][]span
	var through float64
	err := p.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		audio, through = map[capture][]span{}, math.Inf(1)
		if len(windows) > recordedWindows {
			through = windows[recordedWindows].start
			windows = windows[:recordedWindows]
		}
		reads := 0
		for _, w := range windows {
			if err := tx.StreamChildren(recordingStream(w), func(row docstore.ScanRow) (bool, error) {
				if reads++; reads > recordedReads {
					through = as[time.Time](row.Fields["started_at"]).Sub(time.Unix(0, 0)).Seconds()
					return true, nil
				}
				by, spans := conversationAudio(row)
				audio[by] = append(audio[by], spans...)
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
	return audio, through, err
}

// conversationAudio is the exact audio whose words a live recording has, also once it is
// deleted or merged into another. Stored audio is no proof of words: a unit can wait for
// allowance while its recording already counts as having content. The proof is that every
// unit of the last seal landed with words, as units_landed in capture_end.py reads it, and
// that no audio came after that seal, as seal_barrier does. A row that is kept without its words
// takes late audio without reopening, so its seal proves nothing. A merged survivor, as _merged in
// go_session_audio.py reads it, also lists audio of others that its own proof says nothing about.
func conversationAudio(row docstore.ScanRow) (capture, []span) {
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
	return capture{cmp.Or(as[string](f["source"]), "omi"), as[string](f["client_device_id"])}, audioSpans(f)
}

func audioSpans(f map[string]any) (spans []span) {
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
	return spans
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

// Group starts within half a day of the first capture. Chaining overlapping
// lookbacks would let one crowded day block every subsequent day.
type pendingWindow struct {
	span
	files []coveredChunk
}

func pendingWindows(files []coveredChunk, out map[session.IdempotencyKey]float64) []pendingWindow {
	slices.SortFunc(files, func(a, b coveredChunk) int { return cmp.Compare(a.at.start, b.at.start) })
	var windows []pendingWindow
	for _, file := range files {
		if !file.dated {
			out[file.key] = 0
			continue
		}
		start := file.at.start - 2*longestRecording
		if n := len(windows); n == 0 || start-windows[n-1].start >= longestRecording {
			windows = append(windows, pendingWindow{span: span{start, file.at.end}})
		}
		w := &windows[len(windows)-1]
		w.end = max(w.end, file.at.end)
		w.files = append(w.files, file)
	}
	return windows
}

func (s *Store) comparePending(ctx context.Context, a queue.Admitting, files, held []coveredChunk, turn int) (map[session.IdempotencyKey]float64, error) {
	base := map[session.IdempotencyKey]float64{}
	windows := pendingWindows(files, base)
	// Rotate the priority windows independently. Only spare queries and
	// rows may go to held audio on an overdue turn.
	priority := min(recordedWindows, len(windows))
	if len(windows) > 0 && turn > 0 {
		start := turn % len(windows)
		windows = slices.Concat(windows[start:], windows[:start])
	}
	if priority < recordedWindows {
		windows = append(windows, pendingWindows(held, base)...)
	}
	if len(windows) == 0 {
		return base, nil
	}
	var out map[session.IdempotencyKey]float64
	err := s.Plans.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		out = maps.Clone(base)
		remaining := recordedReads + 1
		n := min(recordedWindows, len(windows))
		for i := 0; i < n && remaining > 0; i++ {
			w := windows[i]
			budget := remaining
			// First try even distant empty windows. Later passes can
			// spend the entire budget on the rotating first window.
			if turn == 0 && i < priority {
				budget -= priority - i - 1
			}
			used, err := compareWindow(tx, w, budget, out)
			if err != nil {
				return err
			}
			remaining -= used
		}
		return nil
	})
	return out, err
}

func compareWindow(tx docstore.TenantReadTx, w pendingWindow, budget int, out map[session.IdempotencyKey]float64) (int, error) {
	audio, uncertain := map[capture][]span{}, map[capture][]span{}
	used, through := 0, math.Inf(1)
	stream := recordingStream(w.span)
	stream.Limit = budget
	err := tx.StreamChildren(stream, func(row docstore.ScanRow) (bool, error) {
		used++
		if used == budget {
			through, _ = epoch(row.Fields["started_at"])
			return true, nil
		}
		by, spans := conversationAudio(row)
		if len(spans) > 0 && !unsettledRecording(row.Fields) {
			audio[by] = append(audio[by], spans...)
		} else {
			noteIncomplete(uncertain, row)
		}
		return false, nil
	})
	if err != nil {
		return used, err
	}
	for by, spans := range audio {
		audio[by] = disjoint(spans)
	}
	for _, d := range w.files {
		repeat := repeated(d.at, audio[d.by])
		if repeat > 0 || (d.at.end <= through && !slices.ContainsFunc(uncertain[d.by], func(r span) bool { return r.start < d.at.end && r.end > d.at.start })) {
			out[d.key] = repeat
		}
	}
	return used, nil
}

func unsettledRecording(f map[string]any) bool {
	sealed, _ := epoch(f["record_sealed_at"])
	landed, _ := epoch(f["record_units_landed_seal_at"])
	status := as[string](f["status"])
	return sealed <= 0 || landed != sealed || f["record_audio_closed"] != true ||
		(status != "" && status != "completed") || session.Truthy(f["record_upload_sessions"]) ||
		session.Truthy(f["record_upload_failed"]) || session.Truthy(f["record_audio_partial"])
}

// A saved upload can have audio_files on its own card. Only recording
// or merge evidence makes a missing proof relevant to a pending file.
func noteIncomplete(uncertain map[capture][]span, row docstore.ScanRow) {
	f := row.Fields
	status := as[string](f["status"])
	merged := f["smart_merge"] != nil || session.Truthy(f["sync_merged_from"]) || f["sync_merged_into"] != nil ||
		as[map[string]any](f["external_data"])["merge_metadata"] != nil
	// SessionWriter marks even an upload's own v3 card as recording.
	// Unlike a live recording it will never acquire a recording seal.
	binding := as[string](f["sync_batch_session_id"])
	own := binding != "" && strings.HasSuffix(row.Path, "/conversations/"+binding)
	// Offline sync and legacy final pass can permanently claim an existing
	// card without starting a live upload or requesting a seal.
	lane := f["record_lane_owner"]
	offline := (lane == "batch_sync_v1" || lane == "legacy_final_pass_v1") && f["record_audio_closed"] == nil
	noSeal := lane == nil || offline
	if !merged && noSeal && f["record_sealed_at"] == nil && f["record_audio_closed"] == nil &&
		!session.Truthy(f["record_upload_sessions"]) && !session.Truthy(f["record_upload_failed"]) && !session.Truthy(f["record_audio_partial"]) &&
		status != "in_progress" && (own || (lane == nil && f["recording"] != true)) {
		return
	}
	by := capture{cmp.Or(as[string](f["source"]), "omi"), as[string](f["client_device_id"])}
	start, _ := epoch(f["started_at"])
	end, ok := epoch(f["finished_at"])
	// A legacy recording without a lane has no seal coming. A live lane
	// may still upload past finished_at until it closes or reports a gap.
	ended := status == "completed" && (noSeal || f["record_upload_failed"] == true || session.Truthy(f["record_audio_partial"]))
	if !ok || !(end > start) || (f["record_audio_closed"] != true && !ended) ||
		(status != "" && status != "completed") || session.Truthy(f["record_upload_sessions"]) {
		end = math.Inf(1)
	} else {
		end = lastPossibleAudioEnd(f, end)
	}
	uncertain[by] = append(uncertain[by], span{start, end})
}

func lastPossibleAudioEnd(f map[string]any, end float64) float64 {
	// finished_at can stop at the last words. Later audio extends
	// uncertainty, but cannot itself prove a repeat.
	for _, audio := range audioSpans(f) {
		end = max(end, audio.end)
	}
	for _, raw := range as[[]any](f["audio_files"]) {
		file := as[map[string]any](raw)
		if len(as[[]any](file["chunk_spans"])) == 0 {
			end = max(end, legacyAudioEnd(file))
		}
	}
	return end
}

// audio_file_projection.py estimates the last chunk from its size as
// 16 kHz PCM. Legacy sync also stored whole Opus segments. Allow at least
// the old phone writers' 30-minute rotation interval from the last start.
// This extends uncertainty only. It cannot prove a repeat.
func legacyAudioEnd(file map[string]any) float64 {
	first, last := math.Inf(1), 0.0
	if at, ok := epoch(file["started_at"]); ok {
		first, last = at, at
	}
	for _, timestamp := range as[[]any](file["chunk_timestamps"]) {
		if at, ok := epoch(timestamp); ok {
			first, last = min(first, at), max(last, at)
		}
	}
	if math.IsInf(first, 1) {
		return 0
	}
	const legacyFileSeconds = 30 * 60
	duration, _ := epoch(file["duration"])
	if first+duration <= last {
		return last + max(duration, legacyFileSeconds)
	}
	return max(first+duration, last+legacyFileSeconds)
}
