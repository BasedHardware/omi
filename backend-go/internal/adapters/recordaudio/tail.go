// Package recordaudio assembles retained capture objects before native admission.
package recordaudio

import (
	"bytes"
	"errors"
	"math"
)

const (
	rate      = 16000
	maxFrames = 1800 * rate
	maxRefs   = 4096
	maxUnits  = 128
)

// ErrInvalid indicates malformed or incomplete retained audio.
var ErrInvalid = errors.New("invalid retained record")

// Tail holds the snapshot and fresh barrier clocks, in Unix seconds.
// Missing raw packs require the partial coordinator. Never publish across one.
type Tail struct {
	Snapshot      float64 `json:"snapshot"`
	Current       float64 `json:"current"`
	StrictOverlap bool    `json:"strict_overlap"`
	RawGap        bool    `json:"raw_gap"`
}

func (t Tail) valid(end float64) bool {
	return !t.RawGap && t.Snapshot >= 0 && t.Current >= 0 && end+0.1 >= max(t.Snapshot, t.Current)
}

type assembler struct {
	strict                bool
	prior                 []byte
	origin, start, end    float64
	previous, refs, units int
	pcm                   []byte
	emit                  func(float64, []byte) error
}

func (a *assembler) flush() error {
	if a.refs == 0 {
		return nil
	}
	if a.units >= maxUnits {
		return ErrInvalid
	}
	if err := a.emit(a.start, a.pcm); err != nil {
		return err
	}
	a.units++
	a.pcm = nil
	a.refs = 0
	return nil
}

func (a *assembler) add(stamp float64, pcm []byte) error {
	if !(stamp >= 0 && stamp < 1e11) || len(pcm) == 0 || len(pcm)%2 != 0 {
		return ErrInvalid
	}
	if a.previous == 0 {
		a.origin = stamp
	}
	capture := a.origin + math.RoundToEven((stamp-a.origin)*rate)/rate
	extent := len(pcm) / 2
	if a.previous == 0 {
		return a.accept(capture, pcm, extent)
	}
	overlap := int(math.RoundToEven((a.end - capture) * rate))
	if overlap > a.previous {
		return ErrInvalid
	}
	if overlap > 0 {
		if a.strict && (overlap > extent || !bytes.Equal(pcm[:2*overlap], a.prior[len(a.prior)-2*overlap:])) {
			return ErrInvalid
		}
		if overlap >= extent {
			return nil
		}
		pcm = pcm[overlap*2:]
		capture = a.end
	}
	if capture-a.end > 30 {
		if err := a.flush(); err != nil {
			return err
		}
	}
	return a.accept(capture, pcm, extent)
}

func (a *assembler) accept(capture float64, pcm []byte, extent int) error {
	if a.strict {
		a.prior = pcm
		extent = len(pcm) / 2
	}
	return a.appendObject(capture, pcm, extent)
}

func (a *assembler) appendObject(capture float64, pcm []byte, extent int) error {
	for offset := 0; offset < len(pcm); {
		at := capture + float64(offset)/(rate*2)
		if a.refs == 0 {
			a.start = at
		}
		pos := int(math.RoundToEven((at - a.start) * rate))
		if pos >= maxFrames {
			if err := a.flush(); err != nil {
				return err
			}
			continue
		}
		if pos*2 < len(a.pcm) || a.refs >= maxRefs || a.units >= maxUnits {
			return ErrInvalid
		}
		n := min(len(pcm)-offset, (maxFrames-pos)*2)
		a.pcm = append(a.pcm, make([]byte, pos*2-len(a.pcm))...)
		a.pcm = append(a.pcm, pcm[offset:offset+n]...)
		offset += n
		a.refs++
		// live.py adds each slice to its object's quantized clock. Reconstructing
		// from the unit length moves Finish by one ULP at the 100 ms boundary.
		a.end = capture + float64(offset)/(rate*2)
		if len(a.pcm) == maxFrames*2 {
			if err := a.flush(); err != nil {
				return err
			}
		}
	}
	a.previous = extent
	return nil
}
