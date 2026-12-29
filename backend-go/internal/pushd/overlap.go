package pushd

import (
	"bytes"
	"math"
)

// Conflicts compares a trimmed prefix with the open window. Older ranges have
// no uploaded chunk digest here since playback rebuild runs outside pushd.
func (b *WindowBuffer) Conflicts(a Audio, overlap int) bool {
	w := &b.window
	bps := float64(w.SampleRate * 2)
	high := a.Start + float64(overlap)/bps
	if w.Framed && len(w.Frames) > 0 {
		cursor := a.Start
		for _, frame := range w.Frames {
			lo := max(cursor, frame.Start)
			hi := min(frame.Start+float64(frame.Samples)/float64(w.SampleRate), high)
			if hi <= lo {
				continue
			}
			if lo > cursor+AudioTimelineTolerance {
				return true
			}
			from := int(math.RoundToEven((lo - a.Start) * bps))
			offset := frame.ByteOffset + int(math.RoundToEven((lo-frame.Start)*bps))
			n := int(math.RoundToEven((hi - lo) * bps))
			if !bytes.Equal(span(a.PCM, from, n), span(w.PCM, offset, n)) {
				return true
			}
			cursor = hi
			if cursor >= high-AudioTimelineTolerance {
				return false
			}
		}
		return true
	}
	if len(w.PCM) == 0 || w.Start > a.Start+AudioTimelineTolerance {
		return high > a.Start+AudioTimelineTolerance
	}
	lo := max(w.Start, a.Start)
	if lo >= high-AudioTimelineTolerance {
		return false
	}
	from := int(math.RoundToEven((lo-a.Start)*bps)) &^ 1
	offset := int(math.RoundToEven((lo-w.Start)*bps)) &^ 1
	n := min(overlap-from, len(a.PCM)-from, len(w.PCM)-offset)
	return n > 0 && !bytes.Equal(a.PCM[from:from+n], w.PCM[offset:offset+n])
}

func span(data []byte, start, size int) []byte {
	start = min(len(data), max(start, 0))
	return data[start : start+min(len(data)-start, max(0, size))]
}
