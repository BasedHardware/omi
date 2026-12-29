package playbackworker

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"io"
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Each encrypted object is a sequence of individually authenticated chunks.
// Authenticate one envelope at a time, never allocate from an unchecked
// length prefix, and do not expose a partial object on authentication failure.
type audioReader struct {
	s      Chunks
	source io.Reader
	uid    string
	plain  bytes.Reader
	sealed bytes.Buffer
}

func (s Chunks) decrypted(source io.Reader, uid string) io.Reader {
	return &audioReader{s: s, source: source, uid: uid}
}

func (r *audioReader) Read(dst []byte) (int, error) {
	for r.plain.Len() == 0 {
		if r.s.Codec == nil {
			return 0, pb.ErrInvalid
		}
		var header [4]byte
		if _, err := io.ReadFull(r.source, header[:]); err != nil {
			return 0, err
		}
		r.sealed.Reset()
		r.sealed.Write(header[:])
		n := int64(binary.BigEndian.Uint32(header[:]))
		if _, err := io.CopyN(&r.sealed, r.source, n); err != nil {
			return 0, pb.ErrInvalid
		}
		data, _, err := r.s.Codec.OpenAudioChunk(r.uid, r.sealed.Bytes())
		if err != nil {
			return 0, err
		}
		r.plain.Reset(data)
	}
	return r.plain.Read(dst)
}

// Projection headers carry a packet count and an optional PCM trim length.
// Decode all packets before publishing even when the trim ends early.
func (s Chunks) inlineOpus(source io.Reader, p *pcmSpool) (err error) {
	var header [8]byte
	if _, err = io.ReadFull(source, header[:]); err != nil || s.Opus == nil {
		return pb.ErrInvalid
	}
	count := binary.LittleEndian.Uint32(header[:])
	size := int64(binary.LittleEndian.Uint32(header[4:]))
	decoder, err := s.Opus(pb.Rate)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, decoder.Close()) }()
	start := p.end
	var pcm []byte
	const frameBytes = pb.Rate * 2 / 50
	for range count {
		if _, err = io.ReadFull(source, header[:2]); err != nil {
			return pb.ErrInvalid
		}
		n := int(binary.LittleEndian.Uint16(header[:2]))
		if _, err = io.ReadFull(source, p.buf[:n]); err != nil {
			return pb.ErrInvalid
		}
		pcm, err = decoder.Decode(pcm[:0], p.buf[:n])
		if n == 0 && len(pcm) > frameBytes {
			pcm = pcm[:frameBytes]
		}
		if err != nil || len(pcm) > frameBytes {
			return pb.ErrInvalid
		}
		if size > 0 {
			pcm = pcm[:min(int64(len(pcm)), size-(p.end-start))]
		}
		if _, err = p.Write(pcm); err != nil {
			return err
		}
	}
	_, err = io.Copy(io.Discard, source)
	return err
}

func (s Chunks) inlinePack(ctx context.Context, uid string, c chunk, p *pcmSpool) segment {
	o := c.obj
	if o.Size >= math.MaxInt64 {
		return segment{}
	}
	get := s.Objects.Get(c.bucket, o.Name).IfGenerationMatch(o.Generation)
	if o.Metageneration > 0 {
		get.IfMetagenerationMatch(o.Metageneration)
	}
	resp, err := get.Context(ctx).Download()
	if err != nil {
		return segment{}
	}
	source := &io.LimitedReader{R: resp.Body, N: int64(o.Size) + 1}
	var decoded io.Reader = source
	if strings.HasSuffix(o.Name, ".enc") || o.Metadata["encrypted"] == "true" {
		decoded = s.decrypted(source, uid)
	}
	digest := sha256.New()
	start := p.end
	err = s.unpack(ctx, io.TeeReader(decoded, digest), c, p)
	if errors.Is(err, synchttp.ErrFLACUnavailable) && p.err == nil {
		p.err = err
	}
	err = errors.Join(err, resp.Body.Close())
	key := "pcm_sha256"
	if c.raw {
		key = "sha256"
	}
	n := p.end - start
	if err != nil || source.N != 1 || hex.EncodeToString(digest.Sum(nil)) != o.Metadata[key] || n%2 != 0 || n == 0 || n/2 < int64(c.expected)-1 || n/2 > int64(c.expected)+1 {
		return segment{}
	}
	return segment{start, n}
}

func (s Chunks) unpack(ctx context.Context, src io.Reader, c chunk, p *pcmSpool) error {
	m := c.obj.Metadata
	rateName := "record_sample_rate"
	if c.raw {
		rateName = "sample_rate"
	}
	rate, err := strconv.Atoi(m[rateName])
	if err != nil || rate <= 0 || rate > 384000 {
		return pb.ErrInvalid
	}
	var out io.Writer = p
	if rate != pb.Rate {
		resampled := &rateWriter{out: bufio.NewWriterSize(p, 64<<10), rate: rate}
		if err = s.unpackTo(ctx, src, c, p.buf, rate, resampled); err != nil {
			return err
		}
		if resampled.odd {
			return pb.ErrInvalid
		}
		return resampled.out.Flush()
	}
	return s.unpackTo(ctx, src, c, p.buf, rate, out)
}

func (s Chunks) unpackTo(ctx context.Context, src io.Reader, c chunk, buf []byte, rate int, out io.Writer) error {
	m := c.obj.Metadata
	switch {
	case !c.raw || m["codec"] == "pcm16" && (m["format"] == "" || m["format"] == "pcm16le"):
		_, err := io.CopyBuffer(out, src, buf)
		return err
	case m["codec"] == "pcm8" && m["format"] == "pcm8-u8":
		return expandPCM8(out, src, buf)
	case m["codec"] == "opus" && m["format"] == "omi-wal-uint32le-opus-v1":
		return s.streamWAL(src, c.frames, rate, out)
	case s.AAC && m["codec"] == "aac" && m["format"] == "aac-adts":
		return runDecoder(ctx, "aac", src, out)
	case m["codec"] == "flac":
		if err := runDecoder(ctx, "flac", src, out); err != nil {
			// A failed decoder must never turn a mixed recording into partial success.
			return synchttp.ErrFLACUnavailable
		}
		return nil
	default:
		return pb.ErrInvalid
	}
}

func expandPCM8(out io.Writer, src io.Reader, buf []byte) error {
	for {
		n, err := src.Read(buf[:len(buf)/2])
		for i := n - 1; i >= 0; i-- {
			buf[2*i+1] = buf[i] ^ 0x80
			buf[2*i] = 0
		}
		if _, e := out.Write(buf[:n*2]); e != nil {
			return e
		}
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
	}
}

// Interpolate on the input sample clock across arbitrary I/O boundaries.
type rateWriter struct {
	out                         *bufio.Writer
	rate, previous, index, next int
	low                         byte
	odd                         bool
}

func (w *rateWriter) Write(b []byte) (int, error) {
	for i, v := range b {
		w.odd = !w.odd
		if w.odd {
			w.low = v
			continue
		}
		sample := int((uint16(v)<<8|uint16(w.low))^0x8000) - 32768
		for w.next <= w.index*pb.Rate {
			frac := w.index*pb.Rate - w.next
			value := sample*pb.Rate + (w.previous-sample)*frac
			if value < 0 {
				value -= pb.Rate - 1
			}
			value /= pb.Rate
			if err := w.out.WriteByte(byte(value & 255)); err != nil {
				return i, err
			}
			if err := w.out.WriteByte(byte((value >> 8) & 255)); err != nil {
				return i, err
			}
			w.next += w.rate
		}
		w.index++
		w.previous = sample
	}
	return len(b), nil
}
