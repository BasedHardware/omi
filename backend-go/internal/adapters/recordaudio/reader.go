package recordaudio

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
)

// Walk delivers pinned, decoded PCM in capture order.
type Walk func(context.Context, string, string, func(string, string, int64, int64, float64, []byte) error) error

// Piece identifies a selected source fragment. A pack may supply several fragments.
type Piece struct {
	Bucket         string `json:"Bucket"`
	Path           string `json:"Path"`
	Generation     int64  `json:"Generation"`
	Metageneration int64  `json:"Metageneration"`
}

// Summary is for offline comparison only. Never log object names or return them to the edge.
type Summary struct {
	Pieces          []Piece `json:"Pieces"`
	PCMBytes        int64   `json:"PCMBytes"`
	DurationSeconds float64 `json:"DurationSeconds"`
	PCMSHA256       string  `json:"PCMSHA256"`
}

// InventoryDigest matches Python discovery before any ownership claim.
// GCS bucket and object names cannot contain NUL.
func (s Summary) InventoryDigest() string {
	h := sha256.New()
	for _, p := range s.Pieces {
		h.Write(fmt.Appendf(nil, "%s\x00%s\x00%d\x00", p.Bucket, p.Path, p.Generation))
	}
	return hex.EncodeToString(h.Sum(nil))
}

// Digest binds the second read to the prepared inventory even for byte-identical rewrites.
func (s Summary) Digest() (string, error) {
	b, err := json.Marshal(s)
	if err != nil {
		return "", err
	}
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:]), nil
}

// Read hashes the ordered, overlap-trimmed PCM without retaining prior units.
// All output is provisional until the last object and both Finish clocks pass.
func Read(ctx context.Context, walk Walk, uid, id string, tail Tail, emit func(float64, []byte) error) (Summary, error) {
	var summary Summary
	h := sha256.New()
	a := assembler{strict: tail.StrictOverlap, emit: func(at float64, pcm []byte) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		h.Write(pcm)
		summary.PCMBytes += int64(len(pcm))
		return emit(at, pcm)
	}}
	if walk == nil || tail.RawGap {
		return Summary{}, ErrInvalid
	}
	if err := ctx.Err(); err != nil {
		return Summary{}, err
	}
	err := walk(ctx, uid, id, func(bucket, path string, generation, meta int64, stamp float64, pcm []byte) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		if bucket == "" || path == "" || generation <= 0 || meta <= 0 {
			return ErrInvalid
		}
		summary.Pieces = append(summary.Pieces, Piece{bucket, path, generation, meta})
		return a.add(stamp, pcm)
	})
	if err != nil {
		return Summary{}, err
	}
	if a.previous == 0 || !tail.valid(a.end) {
		return Summary{}, ErrInvalid
	}
	if err := a.flush(); err != nil {
		return Summary{}, err
	}
	if err := ctx.Err(); err != nil {
		return Summary{}, err
	}
	summary.DurationSeconds = float64(summary.PCMBytes) / (2 * rate)
	summary.PCMSHA256 = hex.EncodeToString(h.Sum(nil))
	return summary, nil
}
