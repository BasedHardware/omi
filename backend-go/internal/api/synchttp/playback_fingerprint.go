package synchttp

import (
	"context"
	"crypto"
	"errors"
	"fmt"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func items(value any) []any {
	if list, ok := value.([]any); ok {
		return list
	}
	return nil
}

func playbackRound(value any) any {
	if n, ok := value.(int64); ok {
		return n
	}
	v, err := strconv.ParseFloat(strconv.FormatFloat(heldNumber(value), 'f', 3, 64), 64)
	if err != nil {
		return nil
	}
	return v
}

func legacyPart(file fields) []any {
	stamps := items(file["chunk_timestamps"])
	if len(stamps) == 0 || plain(file["id"]) == "" {
		return nil
	}
	latest := stamps[0]
	for _, v := range stamps {
		if heldNumber(v) > heldNumber(latest) {
			latest = v
		}
	}
	part := []any{file["id"], int64(len(stamps)), playbackRound(latest)}
	if spans := items(file["chunk_spans"]); len(spans) > 0 {
		bounds := make([]any, len(spans))
		for i, raw := range spans {
			span := heldMap(raw)
			start, validStart := playbackNumber(span["start"])
			end, validEnd := playbackNumber(span["end"])
			_, startBool := span["start"].(bool)
			_, endBool := span["end"].(bool)
			if validStart && validEnd && !startBool && !endBool && end > start {
				bounds[i] = []any{playbackRound(start), playbackRound(end)}
			}
		}
		part = append(part, bounds)
	}
	return part
}

func (p AudioPorts) fingerprint(row fields, source bool) (string, error) {
	files := audioFiles(row)
	keys := make([]string, 0, len(files))
	manifest := make([]any, 0, len(files))
	for _, file := range files {
		if !source {
			if plain(file["id"]) != "" && !numericTimestamps(file["chunk_timestamps"]) {
				_, err := internalFailure()
				return "", err
			}
			if part := legacyPart(file); part != nil {
				manifest = append(manifest, part)
				keys = append(keys, plain(file["id"]))
			}
			continue
		}
		entry := fields{}
		for _, k := range []string{"id", "source_fingerprint", "chunk_timestamps", "chunk_spans", "started_at", "duration"} {
			entry[k] = file[k]
		}
		raw, err := p.Encode(entry)
		if err != nil {
			return "", err
		}
		keys = append(keys, string(raw))
		manifest = append(manifest, entry)
	}
	indices := make([]int, len(keys))
	for i := range indices {
		indices[i] = i
	}
	slices.SortStableFunc(indices, func(i, j int) int { return strings.Compare(keys[i], keys[j]) })
	ordered := make([]any, len(indices))
	for i, at := range indices {
		ordered[i] = manifest[at]
	}
	if source {
		origin := row["started_at"]
		if origin == nil {
			origin = row["created_at"]
		}
		return p.audioHash(fields{"format": "dense-gap-collapse-spans-mp3-48k-16khz-v1", "files": ordered, "origin": origin})
	}
	return p.legacyHash(ordered)
}

func (p AudioPorts) legacyHash(ordered []any) (string, error) {
	raw, err := p.Encode(ordered)
	if err != nil {
		return "", err
	}
	if !crypto.SHA1.Available() {
		return "", errors.New("legacy playback fingerprint unavailable")
	}
	h := crypto.SHA1.New()
	if _, err = h.Write(raw); err != nil {
		return "", err
	}
	return fmt.Sprintf("%x", h.Sum(nil))[:12], nil
}

func (p AudioPorts) audioHash(value fields) (string, error) {
	raw, err := p.Encode(value)
	if err != nil {
		return "", err
	}
	return digest(raw), nil
}

func playbackInstant(v any) time.Time {
	if stamp, ok := v.(time.Time); ok {
		return stamp
	}
	if stamp, err := time.Parse(time.RFC3339Nano, plain(v)); err == nil {
		return stamp
	}
	return time.Time{}
}

func playbackOrigin(file fields) time.Time {
	switch file["playback_start"].(type) {
	case int64, float64:
		return time.UnixMicro(int64(math.RoundToEven(heldNumber(file["playback_start"]) * 1e6))).UTC()
	}
	if at := playbackInstant(file["started_at"]); !at.IsZero() {
		return at
	}
	first := math.Inf(1)
	for _, v := range items(file["chunk_timestamps"]) {
		first = min(first, heldNumber(v))
	}
	if math.IsInf(first, 1) {
		return time.Time{}
	}
	return time.UnixMicro(int64(math.RoundToEven(first * 1e6))).UTC()
}

func (p AudioPorts) recordingCuts(record fields, card string) ([][2]time.Time, bool) {
	_, applied := record["deleted_spans"]
	_, pending := record["send_blocked_spans"]
	if !applied && !pending {
		return nil, true
	}
	if p.RecordingCuts == nil {
		return nil, false
	}
	return p.RecordingCuts(record, card)
}

func pieceIntervals(piece fields, origin time.Time, cuts [][2]time.Time) []any {
	intervals := []any{[]any{piece["start"], piece["end"]}}
	for _, w := range cuts {
		start, end := w[0], w[1]
		left, right := start.Sub(origin).Seconds(), end.Sub(origin).Seconds()
		next := []any{}
		for _, interval := range intervals {
			pair := items(interval)
			if heldNumber(pair[1]) <= left || heldNumber(pair[0]) >= right {
				next = append(next, pair)
				continue
			}
			if heldNumber(pair[0]) < left {
				next = append(next, []any{pair[0], left})
			}
			if heldNumber(pair[1]) > right {
				next = append(next, []any{right, pair[1]})
			}
		}
		intervals = next
	}
	return intervals
}

func pieceAlias(id string, files []fields, piece fields) fields {
	for _, file := range files {
		rid, key := plain(file["recording_id"]), plain(file["recording_file_id"])
		if rid == "" {
			rid = id
		}
		if key == "" {
			key = plain(file["id"])
		}
		if rid == piece["recording_id"] && key == piece["audio_file_id"] {
			return file
		}
	}
	return nil
}

type playbackWindows struct {
	damaged bool
	usable  map[string]bool
}

func (p AudioPorts) pieceFingerprint(ctx context.Context, c apix.Call, id string, row fields, windows *playbackWindows) (string, error) {
	windows.usable = map[string]bool{}
	files := audioFiles(row)
	parts := []any{}
	for _, v := range items(row["recording_pieces"]) {
		piece := heldMap(v)
		part := fields{"piece": piece}
		parts = append(parts, part)
		alias := pieceAlias(id, files, piece)
		if alias == nil {
			continue
		}
		rid, file, record, o, err := p.resolve(ctx, c, row, alias, true)
		if err != nil {
			return "", err
		}
		if damaged(alias) || damaged(file) {
			windows.damaged = true
			part["damaged"] = true
			continue
		}
		if o.Status != 0 {
			continue
		}
		origin := playbackOrigin(file)
		if origin.IsZero() || len(items(file["chunk_timestamps"])) == 0 {
			part["pending"] = true
			continue
		}
		cuts, valid := p.recordingCuts(record, id)
		if !valid {
			continue
		}
		windows.include(row, id, rid, part, alias, file, origin, cuts)
	}
	return p.audioHash(fields{"format": "v3-window-pcm-v2", "origin": row["started_at"], "parts": parts})
}

func numericTimestamps(raw any) bool {
	for _, v := range items(raw) {
		switch v.(type) {
		case float64, int64:
		default:
			return false
		}
	}
	return true
}

func mixedAudio(row fields) bool {
	if !heldOrigin(row["v3_recording_ids"]) {
		return false
	}
	meta := heldMap(heldMap(row["external_data"])["merge_metadata"])
	for _, raw := range items(meta["source_details"]) {
		if _, ok := heldMap(raw)["speech"]; ok {
			return true
		}
	}
	return false
}

// Only a typed in-memory grant from the tenant read can authorize target
// bytes. Preserve the original JSON number at equal endpoints for hashing.
func clipTarget(intervals []any, origin time.Time, grants [][2]time.Time) []any {
	clipped := []any{}
	for _, raw := range intervals {
		pair := items(raw)
		a, b := heldNumber(pair[0]), heldNumber(pair[1])
		for _, grant := range grants {
			left, right := grant[0].Sub(origin).Seconds(), grant[1].Sub(origin).Seconds()
			if a >= right || b <= left {
				continue
			}
			start, end := pair[0], pair[1]
			if a < left {
				start = left
			}
			if b > right {
				end = right
			}
			clipped = append(clipped, []any{start, end})
		}
	}
	return clipped
}

func (windows *playbackWindows) include(row fields, id, rid string, part, alias, file fields, origin time.Time, cuts [][2]time.Time) {
	piece := heldMap(part["piece"])
	if intervals := pieceIntervals(piece, origin, cuts); intervals != nil {
		if rid == id && mixedAudio(row) {
			grants, ok := row["_ordinary_audio"].([][2]time.Time)
			if !ok {
				grants = nil
			}
			intervals = clipTarget(intervals, origin, grants)
		}
		if len(intervals) > 0 {
			windows.usable[plain(alias["id"])] = true
		}
		part["recording_id"], part["source"], part["origin"], part["intervals"] = rid, file, origin, intervals
	}
}
