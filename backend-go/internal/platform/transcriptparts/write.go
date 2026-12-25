package transcriptparts

import (
	"bytes"
	"compress/zlib"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"sort"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const (
	segmentsPerPart = 96
	// MaxWriteBytes caps the new part bytes one transaction writes, as Python's edit and
	// promotion paths do.
	MaxWriteBytes = 2 << 20
	groupingField = "speaker_grouping_internal"
)

// Write is a planned multipart transcript: the manifest for the parent and the new parts.
type Write struct {
	// Manifest is the parent's next transcript_segments value.
	Manifest map[string]any
	// Blobs holds each part not already stored, by ID.
	Blobs map[string][]byte
	// Live lists the manifest's part IDs.
	Live []string
}

type part struct {
	fp    string
	blob  []byte
	start float64
	size  int64
}

// ErrFits reports that a transcript already in parts now fits one part. The caller stores
// it inline and retires every previous part, as prepare_write returning None does.
var ErrFits = errors.New("transcriptparts: transcript fits inline")

// Prepare is prepare_write for segments already canonicalized and protected for storage, as
// the inline encoder stores them, in time order. A part whose segments are unchanged keeps
// its ID and boundaries: its fingerprint is Python's, and a previous part Load opened is also
// matched by content, so a fingerprint mismatch never forces a rewrite. now dates shadow
// speaker predictions, as reveal_segments does.
func Prepare(codec crypt.Codec, owner, cid string, segments []any, previous *Manifest, now time.Time) (*Write, error) {
	if !sorted(segments) {
		// Parts are grouped by start time. Out-of-order lines would be reordered.
		return nil, ErrInvalid
	}
	var starts []float64
	if previous != nil {
		starts = previous.starts
	}
	parts, err := cut(codec, owner, AAD(owner, cid), byStarts(segments, starts), now)
	if err != nil {
		return nil, err
	}
	if len(parts) == 1 && previous != nil {
		return nil, ErrFits
	}
	if len(parts) < 2 || len(parts) > maxParts+1 {
		return nil, ErrInvalid
	}
	reuse, err := reusable(codec, owner, previous, now)
	if err != nil {
		return nil, err
	}
	return assemble(cid, parts, previous, reuse)
}

// reusable maps each fingerprint a previous part answers to: the one its manifest stores and,
// for a part Load opened, the one its stored segments give now. The tail is index len(parts).
func reusable(codec crypt.Codec, owner string, previous *Manifest, now time.Time) (map[string]int, error) {
	reuse := map[string]int{}
	if previous == nil {
		return reuse, nil
	}
	for i, fp := range previous.fingerprints {
		reuse[fp] = i
	}
	if previous.tailPrint != "" {
		reuse[previous.tailPrint] = len(previous.parts)
	}
	for i, segments := range previous.opened {
		fp, err := fingerprint(codec, owner, segments, now)
		if err != nil {
			return nil, err
		}
		if _, known := reuse[fp]; !known {
			reuse[fp] = i
		}
	}
	return reuse, nil
}

// cut seals each group in batches of 96 segments.
func cut(codec crypt.Codec, owner string, aad []byte, groups [][]any, now time.Time) ([]part, error) {
	var parts []part
	for _, group := range groups {
		for batch := range slices.Chunk(group, segmentsPerPart) {
			planned, err := partition(codec, owner, aad, batch, now)
			if err != nil {
				return nil, err
			}
			parts = append(parts, planned...)
		}
	}
	return parts, nil
}

// assemble builds the manifest. A part matching a previous part keeps that part's ID and
// size, so its stored bytes are neither written nor retired.
func assemble(cid string, parts []part, previous *Manifest, reuse map[string]int) (*Write, error) {
	tail := parts[len(parts)-1]
	parts = parts[:len(parts)-1]
	if i, kept := reuse[tail.fp]; kept && i == len(previous.parts) {
		tail.blob, tail.size = previous.tail, previous.sizes[i]
	}
	w := &Write{Blobs: map[string][]byte{}}
	prints := make([]string, 0, len(parts))
	sizes := make([]int64, 0, len(parts)+1)
	starts := make([]float64, 0, len(parts)+1)
	total := tail.size
	for _, p := range parts {
		key := ID(p.blob)
		if i, kept := reuse[p.fp]; kept && i < len(previous.parts) {
			key, p.size = previous.parts[i], previous.sizes[i]
		} else {
			w.Blobs[key] = p.blob
		}
		if slices.Contains(w.Live, key) {
			return nil, ErrInvalid
		}
		w.Live = append(w.Live, key)
		prints, sizes, starts = append(prints, p.fp), append(sizes, p.size), append(starts, p.start)
		total += p.size
	}
	if total > maxDecodedTranscript {
		return nil, ErrInvalid
	}
	w.Manifest = map[string]any{
		"format": Format, "body_codec": BodyCodec, "conversation_id": cid,
		"parts": slices.Clone(w.Live), "tail": tail.blob, "fingerprints": prints,
		"starts": append(starts, tail.start), "decoded_sizes": append(sizes, tail.size), "tail_fingerprint": tail.fp,
	}
	return w, nil
}

// partition seals a batch as one part, halving it until every part fits. Each attempt holds
// its sidecars within Python's per-part limits; a split starts again from the original
// batch, so a half within the limits keeps the sidecars the whole could not.
func partition(codec crypt.Codec, owner string, aad []byte, batch []any, now time.Time) ([]part, error) {
	capped := capSidecars(codec, owner, batch)
	plain, err := json.Marshal(capped)
	if err != nil {
		return nil, ErrInvalid
	}
	if len(plain) <= maxDecodedPart {
		var compressed bytes.Buffer
		writer := zlib.NewWriter(&compressed)
		_, writeErr := writer.Write(plain)
		if closeErr := writer.Close(); writeErr != nil || closeErr != nil {
			return nil, ErrInvalid
		}
		blob, sealErr := codec.SealBinaryAAD(owner, compressed.Bytes(), aad)
		if sealErr != nil {
			return nil, sealErr
		}
		if len(blob) <= maxPartBytes {
			fp, printErr := fingerprint(codec, owner, capped, now)
			if printErr != nil {
				return nil, printErr
			}
			start, ok := segmentStart(capped[0])
			if !ok {
				return nil, ErrInvalid
			}
			return []part{{fp: fp, blob: blob, start: start, size: int64(len(plain))}}, nil
		}
	}
	if len(batch) == 1 {
		return nil, ErrInvalid
	}
	first, err := partition(codec, owner, aad, batch[:len(batch)/2], now)
	if err != nil {
		return nil, err
	}
	rest, err := partition(codec, owner, aad, batch[len(batch)/2:], now)
	return append(first, rest...), err
}

// byStarts is _by_starts: the segments grouped by the previous part boundaries.
func byStarts(segments []any, starts []float64) [][]any {
	groups := make([][]any, max(1, len(starts)))
	var cuts []float64
	if len(starts) > 1 {
		cuts = starts[1:]
	}
	for _, item := range segments {
		start, _ := segmentStart(item) // sorted checked every start
		i := sort.Search(len(cuts), func(i int) bool { return cuts[i] > start })
		groups[i] = append(groups[i], item)
	}
	return slices.DeleteFunc(groups, func(g []any) bool { return len(g) == 0 })
}

func sorted(segments []any) bool {
	last := math.Inf(-1)
	for _, item := range segments {
		start, ok := segmentStart(item)
		if !ok || start < last {
			return false
		}
		last = start
	}
	return true
}

func segmentStart(item any) (float64, bool) {
	segment, ok := item.(map[string]any)
	if !ok {
		return 0, false
	}
	return Number(segment["start"])
}

// Number reads a stored or decoded number.
func Number(value any) (float64, bool) {
	switch n := value.(type) {
	case float64:
		return n, !math.IsNaN(n) && !math.IsInf(n, 0)
	case int64:
		return float64(n), true
	case int:
		return float64(n), true
	case json.Number:
		f, err := n.Float64()
		return f, err == nil && !math.IsNaN(f) && !math.IsInf(f, 0)
	}
	return 0, false
}
