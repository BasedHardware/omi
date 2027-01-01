package playbackworker

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"io"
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

func walPacket(src io.Reader, encoded *bytes.Buffer, frames []frame, i, offset int) ([]byte, int, error) {
	var header [4]byte
	if _, err := io.ReadFull(src, header[:]); err != nil {
		if errors.Is(err, io.EOF) && (frames == nil || i == len(frames)) {
			return nil, 0, io.EOF
		}
		return nil, 0, pb.ErrInvalid
	}
	n := int(binary.LittleEndian.Uint32(header[:]))
	encoded.Reset()
	if _, err := io.CopyN(encoded, src, int64(n)); err != nil {
		return nil, 0, pb.ErrInvalid
	}
	packet := encoded.Bytes()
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
	var out boundedPCM
	if err = s.streamWAL(bytes.NewReader(data), frames, rate, &out); err != nil {
		return nil, err
	}
	return out.buf.Bytes(), nil
}

func (s Chunks) streamWAL(src io.Reader, frames []frame, rate int, out io.Writer) (err error) {
	if s.Opus == nil {
		return errRetry
	}
	decoder, err := s.Opus(rate)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, decoder.Close()) }()
	var encoded bytes.Buffer
	var pcm []byte
	offset := 0
	for i := 0; ; i++ {
		packet, samples, e := walPacket(src, &encoded, frames, i, offset)
		if errors.Is(e, io.EOF) {
			return nil
		}
		if e != nil {
			return e
		}
		offset += 4 + len(packet)
		if samples == 0 {
			continue
		}
		if len(packet) == 0 {
			return pb.ErrInvalid
		}
		pcm, err = decoder.Decode(pcm[:0], packet)
		if err != nil || samples > 0 && len(pcm) != samples*2 {
			return pb.ErrInvalid
		}
		if _, err = out.Write(pcm); err != nil {
			return err
		}
	}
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
	var out boundedPCM
	if err := runDecoder(ctx, format, bytes.NewReader(data), &out); err != nil {
		return nil, pb.ErrInvalid
	}
	return out.buf.Bytes(), nil
}

func runDecoder(ctx context.Context, format string, src io.Reader, dst io.Writer) error {
	cmd := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe", "-threads", "1", "-f", "flac", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-f", "s16le", "pipe:1")
	if format == "aac" {
		cmd = exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "pipe", "-threads", "1", "-f", "aac", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-f", "s16le", "pipe:1")
	}
	cmd.Stdin, cmd.Stdout = src, dst
	return cmd.Run()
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
