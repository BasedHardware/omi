package playback

import (
	"cmp"
	"math"
	"slices"
	"strconv"
)

// Rate and Limit bound mono PCM16 at the encoder boundary.
const (
	Rate  = 16000
	Limit = 256 << 20
	// Join drops a gap of up to 1 ms between two chunks, so a file can come out this much shorter per join
	// than the length its windows were cut from.
	joinSamples = 16
	// Any shorter slice has a length that rounds to zero milliseconds.
	minSamples = 8
)

// Span maps a dense artifact interval to the released clients' wall clock.
type Span struct {
	File   string  `json:"file_id" firestore:"file_id"`
	Wall   float64 `json:"wall_offset" firestore:"wall_offset"`
	Offset float64 `json:"artifact_offset" firestore:"artifact_offset"`
	Length float64 `json:"len" firestore:"len"`
}

// Round matches round(float, 3), including binary values just below a tie.
func Round(f float64) float64 {
	n, err := strconv.ParseFloat(strconv.FormatFloat(f, 'f', 3, 64), 64)
	if err != nil {
		return f
	}
	return n
}

// Legacy sorts by capture keys while preserving normalized playback starts.
func Legacy(id string, files []Doc, started any) (Plan, error) {
	var plan Plan
	base := math.Inf(1)
	for _, f := range files {
		ts, err := Timestamps(f)
		if err != nil {
			return Plan{}, err
		}
		if len(ts) == 0 || Text(f["id"]) == "" {
			continue
		}
		v, ok := Number(f["playback_start"])
		if !ok {
			v = ts[0]
		}
		base = min(base, v)
		plan.Parts = append(plan.Parts, Part{Recording: id, File: f, Start: ts[0], Wall: v})
	}
	if t, ok := Instant(started); ok {
		base = float64(t.UnixMicro()) / 1e6
	} else if n, ok := Number(started); ok {
		base = n
	}
	for i := range plan.Parts {
		plan.Parts[i].Wall -= base
	}
	slices.SortStableFunc(plan.Parts, func(a, b Part) int {
		return cmp.Or(cmp.Compare(a.Start, b.Start), cmp.Compare(Text(a.File["id"]), Text(b.File["id"])))
	})
	return plan, nil
}

// Timeline accumulates only captured parts, without inter-part silence.
type Timeline struct {
	PCM   []byte
	Spans []Span
}

// Append clips before encoding. A short window cannot authorize a partial MP3.
func (t *Timeline) Append(p Part, data []byte) error {
	if len(data)%2 != 0 {
		return ErrInvalid
	}
	if p.Windows == nil {
		return t.add(p, 0, data)
	}
	stamps, err := Timestamps(p.File)
	if err != nil {
		return err
	}
	slack := joinSamples * 2 * max(0, len(stamps)-1)
	for _, w := range p.Windows {
		if w.Left < 0 || w.Right <= w.Left || w.Right > float64(Limit)/32000 {
			return ErrInvalid
		}
		a, b := int(w.Left*Rate)*2, int(w.Right*Rate)*2
		if b > len(data)+slack {
			return ErrPending
		}
		b = min(b, len(data))
		if err := t.add(p, w.Left, data[min(a, b):b]); err != nil {
			return err
		}
	}
	return nil
}

func (t *Timeline) add(p Part, left float64, b []byte) error {
	if len(b) == 0 {
		return nil
	}
	// Fewer than 8 samples round to a zero length, which no manifest reader
	// accepts. Skip the inaudible slice so that it cannot fail the whole file.
	length := Round(float64(len(b)) / 32000)
	if length <= 0 {
		return nil
	}
	if len(t.PCM)+len(b) > Limit {
		return ErrInvalid
	}
	t.Spans = append(t.Spans, Span{Text(p.File["id"]), Round(p.Wall + left), Round(float64(len(t.PCM)) / 32000), length})
	t.PCM = append(t.PCM, b...)
	return nil
}

// Covers reports whether spans hold every part and every window of the plan.
// It may refuse a complete manifest whose slice was too short for a span, which
// only costs the caller another render.
func (p *Plan) Covers(spans []Span) bool {
	for _, part := range p.Parts {
		windows := part.Windows
		if windows == nil {
			windows = []Interval{{0, float64(Limit) / 32000}}
		}
		for _, w := range windows {
			if int(w.Right*Rate)-int(w.Left*Rate) < minSamples {
				continue
			}
			if !slices.ContainsFunc(spans, func(s Span) bool {
				return s.File == Text(part.File["id"]) && math.Abs(s.Wall-Round(part.Wall+w.Left)) < 0.0015
			}) {
				return false
			}
		}
	}
	return true
}

// Join fills intra-part gaps and trims overlaps only for authoritative span clocks.
func Join(dst, data []byte, cursor, start float64, spans bool) ([]byte, float64, error) {
	if math.Abs(start-cursor) > float64(Limit)/32000 {
		return nil, 0, ErrInvalid
	}
	pad, trim, next, err := JoinOffsets(int64(len(data)), cursor, start, spans)
	if err != nil || int64(len(dst))+pad+int64(len(data))-trim > Limit {
		return nil, 0, ErrInvalid
	}
	dst = append(dst, make([]byte, pad)...)
	return append(dst, data[trim:]...), next, nil
}

// JoinOffsets returns silence and overlap in bytes, keeping the inline
// stream and bounded artifact encoder on exactly the same sample clock.
func JoinOffsets(size int64, cursor, start float64, spans bool) (pad, trim int64, next float64, err error) {
	gap := start - cursor
	if math.IsNaN(gap) || math.Abs(gap) >= float64(math.MaxInt64)/32000 || size < 0 || size%2 != 0 {
		return 0, 0, 0, ErrInvalid
	}
	if spans && start+0.001 <= cursor {
		trim = int64(-gap*Rate) * 2
		if trim >= size {
			return 0, size, cursor, nil
		}
		start = cursor
	} else if gap > 0 && (!spans || start > cursor+0.001) {
		pad = int64(gap*Rate) * 2
	}
	return pad, trim, start + float64(size-trim)/32000, nil
}
