package playbackworker

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"os/exec"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func (s Chunks) capture(ctx context.Context, data []byte, c chunk, rate int) ([]byte, error) {
	m := c.obj.Metadata
	switch m["codec"] {
	case "pcm16":
		if m["format"] == "" || m["format"] == "pcm16le" {
			return data, nil
		}
	case "pcm8":
		if m["format"] == "pcm8-u8" && len(data) <= pb.Limit/2 {
			out := make([]byte, 2*len(data))
			for i, b := range data {
				out[2*i+1] = b ^ 0x80
			}
			return out, nil
		}
	case "opus":
		if m["format"] == "omi-wal-uint32le-opus-v1" {
			return s.wal(data, c.frames, rate)
		}
	case "flac":
		return decodeStream(ctx, "flac", data)
	case "aac":
		if s.AAC && m["format"] == "aac-adts" {
			return decodeStream(ctx, "aac", data)
		}
	}
	return nil, pb.ErrInvalid
}

func walPacket(data []byte, frames []frame, i, offset int) ([]byte, int, error) {
	if len(data) < 4 {
		return nil, 0, pb.ErrInvalid
	}
	n := int(binary.LittleEndian.Uint32(data))
	if n > len(data)-4 {
		return nil, 0, pb.ErrInvalid
	}
	packet := data[4 : 4+n]
	samples := -1
	if frames != nil {
		if i >= len(frames) {
			return nil, 0, pb.ErrInvalid
		}
		f := frames[i]
		if f.Offset == nil || *f.Offset != offset || f.Bytes != 4+n || checksum(packet) != f.SHA {
			return nil, 0, pb.ErrInvalid
		}
		samples = *f.Samples
	}
	return packet, samples, nil
}

func (s Chunks) wal(data []byte, frames []frame, rate int) (pcm []byte, err error) {
	if s.Opus == nil {
		return nil, errRetry
	}
	decoder, err := s.Opus(rate)
	if err != nil {
		return nil, err
	}
	defer func() { err = errors.Join(err, decoder.Close()) }()
	i, offset := 0, 0
	for len(data) > 0 {
		packet, samples, e := walPacket(data, frames, i, offset)
		if e != nil {
			return nil, e
		}
		n := len(packet)
		data = data[n+4:]
		offset += n + 4
		i++
		if samples == 0 {
			continue
		}
		if n == 0 {
			return nil, pb.ErrInvalid
		}
		before := len(pcm)
		pcm, err = decoder.Decode(pcm, packet)
		if err != nil || len(pcm) > pb.Limit || samples > 0 && len(pcm)-before != samples*2 {
			return nil, pb.ErrInvalid
		}
	}
	if frames != nil && i != len(frames) {
		return nil, pb.ErrInvalid
	}
	return pcm, nil
}

// Limit decoded bytes independently of the size claimed by the container.
type boundedPCM struct{ buf bytes.Buffer }

func (p *boundedPCM) Write(data []byte) (int, error) {
	if len(data) > pb.Limit-p.buf.Len() {
		return 0, pb.ErrInvalid
	}
	return p.buf.Write(data)
}

func decodeStream(ctx context.Context, format string, data []byte) ([]byte, error) {
	cmd := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe", "-threads", "1", "-f", "flac", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-f", "s16le", "pipe:1")
	if format == "aac" {
		cmd = exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe", "-threads", "1", "-f", "aac", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-f", "s16le", "pipe:1")
	}
	var out boundedPCM
	cmd.Stdin, cmd.Stdout = bytes.NewReader(data), &out
	if err := cmd.Run(); err != nil {
		return nil, pb.ErrInvalid
	}
	return out.buf.Bytes(), nil
}

// Match audioop.ratecv's linear interpolation on the whole capture before
// selecting disjoint intervals. Negative fractional samples round down.
func resample(pcm []byte, rate, expected int) ([]byte, error) {
	if rate <= 0 || rate > 384000 || len(pcm)%2 != 0 || len(pcm) == 0 || len(pcm) > pb.Limit {
		return nil, pb.ErrInvalid
	}
	count := rendition(len(pcm)/2, rate)
	if count > pb.Limit/2 || count < expected-1 || count > expected+1 {
		return nil, pb.ErrInvalid
	}
	if rate == pb.Rate {
		return pcm, nil
	}
	out := make([]byte, count*2)
	sample := func(i int) int { return int(binary.LittleEndian.Uint16(pcm[i*2:])^0x8000) - 32768 }
	for i := range count {
		index, frac := i*rate/pb.Rate, i*rate%pb.Rate
		v := sample(index) * pb.Rate
		if frac != 0 {
			v += (sample(index+1) - sample(index)) * frac
		}
		if v < 0 {
			v -= pb.Rate - 1
		}
		binary.LittleEndian.PutUint16(out[2*i:], uint16((v/pb.Rate)&0xffff))
	}
	return out, nil
}
