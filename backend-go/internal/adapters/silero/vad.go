// Package silero scores the Python listen service's pinned VAD model.
package silero

import (
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"math"
)

const (
	window      = 512
	history     = 64
	modelDigest = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
)

// Model shares inference weights across sessions. Close it after sessions end.
type Model struct {
	engine *engine
}

// Open verifies the model shipped by Python before opening the inference session.
func Open(data []byte) (*Model, error) {
	digest := sha256.Sum256(data)
	if hex.EncodeToString(digest[:]) != modelDigest {
		return nil, errors.New("unexpected Silero model digest")
	}
	engine, err := openEngine(data)
	if err != nil {
		return nil, err
	}
	return &Model{engine: engine}, nil
}

// Close releases the inference session.
func (m *Model) Close() { m.engine.close() }

// Stream has one connection's recurrent state and PCM window grid.
type Stream struct {
	model      *Model
	input      [history + window]float32
	state      [256]float32
	samples    uint64
	partial    byte
	hasPartial bool
}

// Stream starts a new window grid and recurrent state at sample zero.
func (m *Model) Stream() *Stream { return &Stream{model: m} }

// Append consumes even and odd-sized PCM16LE chunks without changing the grid.
func (s *Stream) Append(dst []float32, pcm []byte) (uint64, []float32, error) {
	first := s.samples / window * window
	if s.hasPartial && len(pcm) != 0 {
		s.hasPartial = false
		sample := uint16(s.partial) | uint16(pcm[0])<<8
		var err error
		dst, err = s.sample(dst, sample)
		if err != nil {
			return first, dst, err
		}
		pcm = pcm[1:]
	}
	for len(pcm) >= 2 {
		var err error
		dst, err = s.sample(dst, binary.LittleEndian.Uint16(pcm))
		if err != nil {
			return first, dst, err
		}
		pcm = pcm[2:]
	}
	if len(pcm) != 0 {
		s.partial, s.hasPartial = pcm[0], true
	}
	return first, dst, nil
}

func (s *Stream) sample(dst []float32, sample uint16) ([]float32, error) {
	s.input[history+int(s.samples%window)] = float32(int32(sample^0x8000)-32768) / 32768
	s.samples++
	if s.samples%window != 0 {
		return dst, nil
	}
	prob, err := s.model.engine.run(&s.input, &s.state)
	if err != nil {
		return dst, err
	}
	if math.IsNaN(float64(prob)) || prob < 0 || prob > 1 {
		return dst, errors.New("invalid Silero probability")
	}
	copy(s.input[:history], s.input[window:])
	return append(dst, prob), nil
}
