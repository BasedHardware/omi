package syncaudio

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// pythonValue covers the stored Firestore types in compute_audio_files_fingerprint.
// A datetime is Python's str(datetime), including the UTC offset, not RFC3339.
func pythonValue(raw any) (pushd.JSONValue, error) {
	switch v := raw.(type) {
	case nil:
		return pushd.JNull(), nil
	case string:
		return pushd.JStr(v), nil
	case int64:
		return pushd.JInt(v), nil
	case float64:
		return pushd.JFloat(v), nil
	case time.Time:
		layout := "2006-01-02 15:04:05"
		if v.Nanosecond() != 0 {
			layout += ".000000"
		}
		return pushd.JStr(v.UTC().Format(layout + "-07:00")), nil
	case []any:
		items := make([]pushd.JSONValue, len(v))
		for i, item := range v {
			value, err := pythonValue(item)
			if err != nil {
				return pushd.JNull(), err
			}
			items[i] = value
		}
		return pushd.JList(items...), nil
	case map[string]any:
		var fields []pushd.JSONMember
		for k, item := range v {
			value, err := pythonValue(item)
			if err != nil {
				return pushd.JNull(), err
			}
			fields = append(fields, pushd.JSONMember{Key: k, Value: value})
		}
		return pushd.JObject(fields...), nil
	default:
		return pushd.JNull(), synchttp.ErrUnavailable
	}
}

func fingerprint(row synchttp.AudioConversation) (string, error) {
	style := pushd.JSONStyle{SortKeys: true}
	type part struct {
		encoded []byte
		value   pushd.JSONValue
	}
	var parts []part
	for _, f := range row.Files {
		fields := map[string]any{}
		for _, key := range []string{"id", "source_fingerprint", "chunk_timestamps", "chunk_spans", "started_at", "duration"} {
			fields[key] = f[key]
		}
		value, err := pythonValue(fields)
		if err != nil {
			return "", err
		}
		encoded, err := value.Encode(style)
		if err != nil {
			return "", err
		}
		parts = append(parts, part{encoded, value})
	}
	slices.SortFunc(parts, func(a, b part) int { return bytes.Compare(a.encoded, b.encoded) })
	files := make([]pushd.JSONValue, len(parts))
	for i, p := range parts {
		files[i] = p.value
	}
	start := row.Started
	if start == nil {
		start = row.Created
	}
	origin, err := pythonValue(start)
	if err != nil {
		return "", err
	}
	payload, err := pushd.JObject(
		pushd.JSONMember{Key: "format", Value: pushd.JStr("dense-gap-collapse-spans-mp3-48k-16khz-v1")},
		pushd.JSONMember{Key: "files", Value: pushd.JList(files...)},
		pushd.JSONMember{Key: "origin", Value: origin},
	).Encode(style)
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(payload)
	return hex.EncodeToString(sum[:]), nil
}

func (s *Player) conversation(ctx context.Context, r synchttp.PlaybackRequest, prefix string) (map[string]any, error) {
	row := r.Snapshot
	fp, err := fingerprint(row)
	if err != nil || row.Stamp["audio_files_fingerprint"] != fp || row.Artifact != "" && row.Artifact != fp {
		return nil, synchttp.ErrUnavailable
	}
	obj, err := s.lookup(ctx, "playback/"+prefix+"conversation-"+fp+".mp3")
	if err != nil {
		return nil, synchttp.ErrUnavailable
	}
	link, err := s.Sign(ctx, obj.Name, time.Hour)
	if err != nil {
		return nil, synchttp.ErrUnavailable
	}
	var spans []map[string]any
	raw, ok := row.Stamp["spans"].([]any)
	if !ok || len(raw) == 0 {
		return nil, synchttp.ErrUnavailable
	}
	for _, v := range raw {
		span, ok := v.(map[string]any)
		if !ok {
			return nil, synchttp.ErrUnavailable
		}
		spans = append(spans, map[string]any{"file_id": span["file_id"], "wall_offset": span["wall_offset"],
			"artifact_offset": span["artifact_offset"], "len": span["len"]})
	}
	return map[string]any{"status": "cached", "signed_url": link, "content_type": "audio/mpeg",
		"duration": row.Stamp["duration"], "captured_duration": row.Stamp["captured_duration"], "spans": spans}, nil
}

// sourceMatches checks the immutable encoded-object subset of playback_identity.source_fingerprint.
// A projection that needs a raw fragment or a different sibling cannot match this hash.
func sourceMatches(parts []chunk, primary, expected string) bool {
	if manifestMatches(parts, primary, expected, false) {
		return true
	}
	// Older stamps used the filename clock. Only change that lookup key,
	// retaining all span, checksum and generation evidence.
	return slices.ContainsFunc(parts, func(p chunk) bool { return p.first != p.start }) && manifestMatches(parts, primary, expected, true)
}

func (p chunk) lookupTime(legacy bool) float64 {
	if legacy {
		return p.first
	}
	return p.start
}

func manifestMatches(parts []chunk, primary, expected string, legacy bool) bool {
	items := make([]any, 0, len(parts))
	for _, p := range parts {
		o := p.object
		if o.Size > maxBytes {
			return false
		}
		item := map[string]any{"bucket": nil, "path": o.Name, "generation": o.Generation, "size": int64(o.Size),
			"md5_hash": nil, "crc32c": nil, "timestamp": p.lookupTime(legacy), "span": nil}
		if p.bucket != primary {
			item["bucket"] = p.bucket
		}
		if o.Md5Hash != "" {
			item["md5_hash"] = o.Md5Hash
		}
		if o.Crc32c != "" {
			item["crc32c"] = o.Crc32c
		}
		if p.span {
			count, err := strconv.ParseInt(o.Metadata["v2_samples"], 10, 64)
			if err != nil {
				return false
			}
			span := map[string]any{"start": p.start, "samples": count, "sample_rate": int64(rate)}
			if start, err := strconv.ParseFloat(o.Metadata["v2_playback_start"], 64); err == nil && finite(start) && start <= p.start {
				span["playback_start"] = start
			}
			item["span"] = span
		}
		items = append(items, item)
	}
	payload, err := pythonValue(map[string]any{"format": "mp3-48k-16khz-gapfill-v1", "chunks": items})
	if err != nil {
		return false
	}
	raw, err := payload.Encode(pushd.JSONStyle{SortKeys: true})
	sum := sha256.Sum256(raw)
	return err == nil && expected == hex.EncodeToString(sum[:])
}
