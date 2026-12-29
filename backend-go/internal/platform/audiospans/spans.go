// Package audiospans decodes the stored AudioFile format from backend/models/playback_spans.py.
package audiospans

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"io"
	"maps"
	"math"
	"slices"
	"strings"
)

var errInvalid = errors.New("invalid packed audio spans")

// File expands one packed file without changing its source map or numeric timestamp types.
func File(file map[string]any) (map[string]any, error) {
	value, packed := file["chunk_spans"].(string)
	if !packed {
		return file, nil
	}
	data, ok := strings.CutPrefix(value, "z1:")
	stamps, list := file["chunk_timestamps"].([]any)
	if !ok || !list || len(stamps) == 0 || len(stamps) > 10000 || strings.ContainsAny(data, "\r\n") {
		return nil, errInvalid
	}
	compressed, err := base64.StdEncoding.DecodeString(data)
	if err != nil {
		return nil, errInvalid
	}
	b := bytes.NewReader(compressed)
	stream, err := zlib.NewReader(b)
	if err != nil {
		return nil, errInvalid
	}
	size := 16 * len(stamps)
	raw, err := io.ReadAll(io.LimitReader(stream, int64(size+1)))
	if stream.Close() != nil || err != nil || len(raw) != size || b.Len() != 0 {
		return nil, errInvalid
	}
	spans := make([]any, len(stamps))
	for i := range stamps {
		start := math.Float64frombits(binary.BigEndian.Uint64(raw[i*16:]))
		end := math.Float64frombits(binary.BigEndian.Uint64(raw[i*16+8:]))
		if !(end > start) || math.IsInf(start, 0) || math.IsInf(end, 0) {
			return nil, errInvalid
		}
		spans[i] = map[string]any{"start": start, "end": end}
	}
	out := maps.Clone(file)
	out["chunk_spans"] = spans
	return out, nil
}

// Expand replaces packed files on the given row without mutating shared storage slices.
func Expand(row map[string]any) error {
	files, ok := row["audio_files"].([]any)
	if !ok {
		return nil
	}
	var out []any
	for i, raw := range files {
		f, valid := raw.(map[string]any)
		if !valid {
			continue
		}
		if _, packed := f["chunk_spans"].(string); !packed {
			continue
		}
		expanded, err := File(f)
		if err != nil {
			return err
		}
		if out == nil {
			out = slices.Clone(files)
		}
		out[i] = expanded
	}
	if out != nil {
		row["audio_files"] = out
	}
	return nil
}

// ForDisplay expands a response without modifying the stored row. Omit only broken
// files and the artifact that depends on them. Playback authority still uses Expand.
func ForDisplay(row map[string]any) map[string]any {
	files, _ := row["audio_files"].([]any)
	var out []any
	for i, raw := range files {
		f, _ := raw.(map[string]any)
		if _, packed := f["chunk_spans"].(string); packed {
			if out == nil {
				out = make([]any, i, len(files))
				copy(out, files[:i])
			}
			expanded, err := File(f)
			if err != nil {
				continue
			}
			raw = expanded
		}
		if out != nil {
			out = append(out, raw)
		}
	}
	if out == nil {
		return row
	}
	shown := maps.Clone(row)
	shown["audio_files"] = out
	if len(out) != len(files) {
		shown["audio_status"] = "sound unavailable"
		delete(shown, "conversation_audio")
	}
	return shown
}
