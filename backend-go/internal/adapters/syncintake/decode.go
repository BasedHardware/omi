// Package syncintake admits original sync WALs to the Go Batch session log.
package syncintake

import (
	"cmp"
	"context"
	"encoding/binary"
	"math"
	"slices"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// PacketDecoder decodes one mono 16 kHz Opus stream in frame order.
type PacketDecoder interface {
	Decode([]byte, []byte) ([]byte, error)
	Close() error
}

const (
	sampleRate = 16000
	maxPCM     = 3600 * sampleRate * 2
)

// decode mirrors capture_decode.decode_units. Never acknowledge a good
// prefix, or drop a bad file from a batch containing a healthy sibling.
func (s *Store) decode(ctx context.Context, files []api.File, data [][]byte) ([]session.Audio, error) {
	order := make([]int, len(files))
	for i := range files {
		order[i] = i
	}
	slices.SortFunc(order, func(i, j int) int {
		return cmp.Or(cmp.Compare(files[i].Timestamp, files[j].Timestamp), cmp.Compare(files[i].Name, files[j].Name))
	})
	var chunks []session.Audio
	var start float64
	var pcm []byte
	left := maxPCM
	flush := func() {
		chunks = append(chunks, wave(start, pcm))
		pcm = nil
	}
	for _, i := range order {
		raw, err := s.samples(ctx, files[i].Name, data[i], left)
		if err != nil {
			return nil, err
		}
		stamp := files[i].Timestamp
		end := start + float64(len(pcm))/(sampleRate*2)
		gap := int(math.RoundToEven((stamp - end) * sampleRate))
		if len(pcm) > 0 && (gap < 0 || gap > 30*sampleRate || len(pcm)+2*gap >= maxPCM) {
			flush()
		}
		if len(pcm) == 0 {
			start = stamp
		} else if gap > 0 {
			pcm = append(pcm, make([]byte, 2*gap)...)
		}
		left -= len(raw)
		for offset := 0; offset < len(raw); {
			n := min(maxPCM-len(pcm), len(raw)-offset)
			pcm = append(pcm, raw[offset:offset+n]...)
			offset += n
			if len(pcm) == maxPCM {
				flush()
				start = stamp + float64(offset)/(sampleRate*2)
			}
		}
	}
	if len(pcm) > 0 {
		flush()
	}
	if len(chunks) == 0 || len(chunks) > 128 {
		return nil, api.ErrDecodeFailed
	}
	return chunks, nil
}

func (s *Store) samples(ctx context.Context, name string, raw []byte, left int) (samples []byte, failure error) {
	rate, width, frameLimit := api.WALFormat(name)
	if rate < 8000 || rate > 48000 {
		return nil, api.ErrDecodeFailed
	}
	var d PacketDecoder
	if frameLimit > 0 {
		var err error
		d, err = s.Opus()
		if err != nil {
			return nil, api.ErrUnavailable
		}
		defer func() {
			if d.Close() != nil {
				samples, failure = nil, api.ErrUnavailable
			}
		}()
	}
	return readFrames(ctx, raw, d, rate, width, frameLimit, left)
}

func readFrames(ctx context.Context, raw []byte, d PacketDecoder, rate, width, frameLimit, left int) ([]byte, error) {
	var pcm []byte
	for len(raw) > 0 {
		if ctx.Err() != nil {
			return nil, api.ErrUnavailable
		}
		if len(raw) < 4 {
			return nil, api.ErrDecodeFailed
		}
		n := int(binary.LittleEndian.Uint32(raw))
		raw = raw[4:]
		if n == 0 || n > 65536 || n > len(raw) {
			return nil, api.ErrDecodeFailed
		}
		frame := raw[:n]
		raw = raw[n:]
		var err error
		pcm, err = appendFrame(d, pcm, frame, width, frameLimit)
		if err != nil {
			return nil, err
		}
		if len(pcm) > maxPCM || len(pcm) > 0 && ((len(pcm)/2-1)*sampleRate/rate+1)*2 > left {
			return nil, api.ErrUnavailable
		}
	}
	if len(pcm) == 0 {
		return nil, api.ErrDecodeFailed
	}
	if rate == sampleRate {
		return pcm, nil
	}
	return resample(pcm, rate), nil
}

// audioop.ratecv starts at the first input sample, interpolates signed
// samples at 32-bit precision and discards the low 16 bits on output.
func resample(raw []byte, rate int) []byte {
	count := (len(raw)/2-1)*sampleRate/rate + 1
	out := make([]byte, 2*count)
	read := func(i int) int64 {
		v := int64(binary.LittleEndian.Uint16(raw[2*i:]))
		if v >= 32768 {
			v -= 65536
		}
		return v << 16
	}
	for i := range count {
		j, r := i*rate/sampleRate, i*rate%sampleRate
		sample := read(j)
		if r != 0 {
			sample = (sample*int64(sampleRate-r) + read(j+1)*int64(r)) / sampleRate
		}
		binary.LittleEndian.PutUint16(out[2*i:], uint16((sample>>16)&65535))
	}
	return out
}

func wave(start float64, pcm []byte) session.Audio {
	size := len(pcm)
	if size < 0 || size > maxPCM {
		return session.Audio{}
	}
	n := uint32(size)
	b := make([]byte, 44+len(pcm))
	copy(b, "RIFF")
	binary.LittleEndian.PutUint32(b[4:], n+36)
	copy(b[8:], "WAVEfmt ")
	binary.LittleEndian.PutUint32(b[16:], 16)
	binary.LittleEndian.PutUint16(b[20:], 1)
	binary.LittleEndian.PutUint16(b[22:], 1)
	binary.LittleEndian.PutUint32(b[24:], sampleRate)
	binary.LittleEndian.PutUint32(b[28:], sampleRate*2)
	binary.LittleEndian.PutUint16(b[32:], 2)
	binary.LittleEndian.PutUint16(b[34:], 16)
	copy(b[36:], "data")
	binary.LittleEndian.PutUint32(b[40:], n)
	copy(b[44:], pcm)
	silent := true
	for i := 0; i < len(pcm); i += 2 {
		sample := binary.LittleEndian.Uint16(pcm[i:])
		if sample > 32 && sample < 65536-32 {
			silent = false
			break
		}
	}
	return session.Audio{Bytes: b, CaptureStart: start, Duration: float64(len(pcm)) / (sampleRate * 2), Silent: silent, Route: session.GPU}
}

func appendFrame(d PacketDecoder, pcm, frame []byte, width, frameLimit int) ([]byte, error) {
	switch {
	case d != nil:
		before := len(pcm)
		var err error
		pcm, err = d.Decode(pcm, frame)
		if err != nil || len(pcm) <= before || len(pcm)-before > frameLimit*2 || len(pcm)%2 != 0 {
			return nil, api.ErrDecodeFailed
		}
	case width == 1:
		for _, v := range frame {
			pcm = append(pcm, 0, v^128)
		}
	case len(frame)%2 != 0:
		return nil, api.ErrDecodeFailed
	default:
		pcm = append(pcm, frame...)
	}

	return pcm, nil
}
