package playbackworker

import (
	"errors"
	"io"
	"math"
	"os"
	"slices"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Keep one private descriptor. Each distinct payload is stored once, even
// when a pack supplies disjoint windows. No silence is written to disk.
type pcmSpool struct {
	file *os.File
	buf  []byte
	end  int64
	err  error
}

func openSpool() (*pcmSpool, error) {
	f, err := privateAudioFile()
	if err != nil {
		return nil, err
	}
	return &pcmSpool{file: f, buf: make([]byte, 64<<10)}, nil
}

func (p *pcmSpool) Close() error { return p.file.Close() }

func (p *pcmSpool) Write(b []byte) (int, error) {
	if p.err != nil {
		return 0, p.err
	}
	n, err := p.file.Write(b)
	p.end += int64(n)
	p.err = err
	return n, err
}

type segment struct{ start, size int64 }

func (b segment) fragment(c chunk) segment {
	if c.frames == nil && c.offset == 0 && c.count == c.expected {
		return b
	}
	if c.offset < 0 || c.count <= 0 || int64(c.offset+c.count) > b.size/2 {
		return segment{}
	}
	return segment{b.start + 2*int64(c.offset), 2 * int64(c.count)}
}

type silence struct{}

func (silence) Read(p []byte) (int, error) { clear(p); return len(p), nil }

type playbackBody struct {
	io.Reader
	io.Closer
}

func (p *pcmSpool) merge(stamps []float64, results map[float64]segment, spans map[float64]float64) (io.ReadCloser, int64, error) {
	stamped := true
	for t := range results {
		if _, ok := spans[t]; !ok {
			stamped = false
			break
		}
	}
	if stamped {
		stamps = stamps[:0]
		for t := range results {
			stamps = append(stamps, t)
		}
		slices.Sort(stamps)
	}
	cursor := stamps[0]
	if stamped {
		cursor = spans[cursor]
	}
	var parts []io.Reader
	var size int64
	for _, t := range stamps {
		b, ok := results[t]
		if !ok {
			continue
		}
		start := t
		if stamped {
			start = spans[t]
		}
		pad, trim, next, err := pb.JoinOffsets(b.size, cursor, start, stamped)
		if err != nil || pad > math.MaxInt64-size-(b.size-trim) {
			return nil, 0, errors.Join(pb.ErrInvalid, p.Close())
		}
		if pad > 0 {
			parts = append(parts, io.LimitReader(silence{}, pad))
		}
		parts = append(parts, io.NewSectionReader(p.file, b.start+trim, b.size-trim))
		size += pad + b.size - trim
		cursor = next
	}
	if size == 0 {
		return nil, 0, p.Close()
	}
	return playbackBody{io.MultiReader(parts...), p}, size, nil
}
