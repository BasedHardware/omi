package sessionstore

import (
	"cmp"
	"context"
	"maps"
	"math"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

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

func (s *Store) comparePending(ctx context.Context, a queue.Admitting, files, held []coveredChunk, turn int, look *recordingLook) (map[session.IdempotencyKey]float64, error) {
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
		look.reads = 0
		remaining := look.limit + 1
		n := min(recordedWindows, len(windows))
		for i := 0; i < n && remaining > 0; i++ {
			w := windows[i]
			budget := remaining
			// First try even distant empty windows. Later passes can
			// spend the entire budget on the rotating first window.
			if turn == 0 && i < priority {
				budget -= priority - i - 1
			}
			used, err := s.compareWindow(tx, w, budget, out)
			look.reads += used
			if err != nil {
				return err
			}
			remaining -= used
		}
		return nil
	})
	return out, err
}

func (s *Store) compareWindow(tx docstore.TenantReadTx, w pendingWindow, budget int, out map[session.IdempotencyKey]float64) (int, error) {
	look := recordingLook{onDamage: s.ObserveDamage}
	audio, uncertain := map[capture][]span{}, map[capture][]span{}
	used, through := 0, math.Inf(1)
	stream := recordingStream(w.span, false)
	stream.Limit = budget
	err := tx.StreamChildren(stream, func(row docstore.ScanRow) (bool, error) {
		used++
		if used == budget {
			through, _ = epoch(row.Fields["started_at"])
			return true, nil
		}
		if !look.expandRecording(row) {
			return false, nil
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
		if overlaps(d.at, look.unknown[d.by]) {
			continue
		}
		repeat := repeated(d.at, audio[d.by])
		if repeat > 0 || (d.at.end <= through && !overlaps(d.at, uncertain[d.by])) {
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

// Archive timestamps bound the wait for ordinary live rows. They cannot
// rule out later audio on a broken upload, a merged card or an active upload.
func archiveBounds(f map[string]any, merged bool) bool {
	if merged || session.Truthy(f["record_upload_sessions"]) || session.Truthy(f["record_upload_failed"]) || f["record_transcription_empty"] != nil {
		return false
	}
	// The archive can be empty while an offline upload or an earlier
	// partial result still carries audio for these seconds.
	if len(as[[]any](f["audio_files"])) > 0 && (session.Truthy(f["record_audio_partial"]) ||
		(f["recording"] == true && f["record_lane_owner"] != session.RecordLaneOwner)) {
		return false
	}
	return f["server_batch_audio_received"] != nil || f["server_batch_audio_closed"] != nil || f["server_batch_audio_end"] != nil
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
	by := recordedBy(row)
	if archiveBounds(f, merged) {
		if at, ok := waitingAudio(row); ok {
			uncertain[by] = append(uncertain[by], at)
		}
		return
	}
	uncertain[by] = append(uncertain[by], incompleteSpan(f, noSeal))
}

func incompleteSpan(f map[string]any, noSeal bool) span {
	status := as[string](f["status"])
	start, _ := epoch(f["started_at"])
	end, ok := epoch(f["finished_at"])
	// A legacy recording without a lane has no seal coming. A live lane
	// may still upload past finished_at until it closes or reports a gap.
	ended := status == "completed" && (noSeal || f["record_upload_failed"] == true || session.Truthy(f["record_audio_partial"]))
	if !ok || !(end > start) || (f["record_audio_closed"] != true && !ended) ||
		(status != "" && status != "completed") || session.Truthy(f["record_upload_sessions"]) {
		end = math.Inf(1)
	} else {
		last, _ := epoch(f["server_batch_audio_end"])
		end = lastPossibleAudioEnd(f, max(end, last))
	}
	return span{start, end}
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
