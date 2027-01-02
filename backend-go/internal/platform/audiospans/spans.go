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

	"github.com/prometheus/client_golang/prometheus"
)

// NewDamageCounter counts decode failures without identifiers, including repeated reads.
func NewDamageCounter() prometheus.Counter {
	return prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_go_batch_session_audio_damaged_total",
		Help: "Reads of invalid packed audio spans, including retries (playback-spans-z1, playback-damage-v2).",
	})
}

var errInvalid = errors.New("invalid packed audio spans")

// File expands one packed file without changing its source map or numeric timestamp types.
func File(file map[string]any, onDamage func()) (map[string]any, error) {
	out, err := decode(file)
	if err != nil && onDamage != nil {
		onDamage()
	}
	return out, err
}

func decode(file map[string]any) (map[string]any, error) {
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
func Expand(row map[string]any, onDamage func()) error {
	out, err := expand(row, false, onDamage)
	if out != nil {
		row["audio_files"] = out
	}
	return err
}

// ForPlayback keeps damaged files addressable by ID. A string left after expansion
// denotes unavailable audio and must never authorize signing or building that file.
func ForPlayback(row map[string]any, onDamage func()) {
	if out, err := expand(row, true, onDamage); err == nil && out != nil {
		row["audio_files"] = out
	}
}

func expand(row map[string]any, partial bool, onDamage func()) ([]any, error) {
	files, ok := row["audio_files"].([]any)
	if !ok {
		return nil, nil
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
		expanded, err := decode(f)
		if err != nil {
			if row["deleted"] != true && onDamage != nil {
				onDamage()
			}
			if partial {
				continue
			}
			return nil, err
		}
		if out == nil {
			out = slices.Clone(files)
		}
		out[i] = expanded
	}
	return out, nil
}

// ForDisplay expands a response without modifying the stored row. Omit only broken
// files and the artifact that depends on them. Playback routes use ForPlayback to retain IDs.
func ForDisplay(row map[string]any, onDamage func()) map[string]any {
	files, ok := row["audio_files"].([]any)
	if !ok {
		return row
	}
	var out []any
	for i, raw := range files {
		f, valid := raw.(map[string]any)
		if _, packed := f["chunk_spans"].(string); valid && packed {
			if out == nil {
				out = make([]any, i, len(files))
				copy(out, files[:i])
			}
			expanded, err := File(f, onDamage)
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
