package playbackworker

import (
	"context"
	"encoding/binary"
	"math"
	"net/http"
	"strconv"
	"strings"

	gcs "google.golang.org/api/storage/v1"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func rawSamples(o *gcs.Object) int {
	a, ok := parsed(o.Metadata["capture_start"])
	b, valid := parsed(o.Metadata["capture_end"])
	if !ok || !valid || b <= a || b-a > float64(pb.Limit)/32000 {
		return 0
	}
	return int(math.RoundToEven((b - a) * pb.Rate))
}

// A raw pack can supply disjoint holes. Never project a gapped or framed
// receipt as one wall interval, even when its PCM length happens to match.
func uncovered(rows, items []chunk) ([]chunk, error) {
	for _, pack := range rows {
		start, count := pack.stamp, pack.count
		a := math.RoundToEven(start * pb.Rate)
		b := a + float64(count)
		var cuts []pb.Interval
		for _, c := range items {
			if c.span != nil {
				cuts = append(cuts, pb.Interval{Left: math.RoundToEven(c.stamp * pb.Rate), Right: math.RoundToEven(c.end() * pb.Rate)})
			} else if c.stamp >= start && c.stamp < pack.until {
				cuts = []pb.Interval{{Left: a, Right: b}}
				break
			}
		}
		for _, window := range pb.SubtractSpans(a, b, cuts) {
			stamp := start
			if window.Left != a || window.Right != b {
				stamp = window.Left / pb.Rate
			}
			n := int(window.Right - window.Left)
			c := pack
			c.stamp, c.offset, c.count = stamp, pack.offset+int(window.Left-a), n
			c.span = doc{"start": stamp, "samples": int64(n), "sample_rate": int64(pb.Rate)}
			items = append(items, c)
			if len(items) > 10000 {
				return nil, errRetry
			}
		}
	}
	return items, nil
}

func (s Chunks) payload(ctx context.Context, uid string, c chunk, limit int64) ([]byte, error) {
	o := c.obj
	if limit <= 0 || o.Size > uint64(limit) || o.Size == 0 {
		return nil, pb.ErrInvalid
	}
	data, err := download(ctx, s.Objects, c.bucket, o.Name, o.Generation, o.Metageneration, limit)
	if status(err, http.StatusPreconditionFailed) {
		return nil, ErrChanged
	}
	if err != nil {
		return nil, err
	}
	if uint64(len(data)) != o.Size {
		return nil, errRetry
	}
	if strings.HasSuffix(o.Name, ".enc") || o.Metadata["encrypted"] == "true" {
		data, err = s.open(uid, data)
		if err != nil {
			return nil, err
		}
	}
	return data, nil
}

func fragment(pcm []byte, c chunk) ([]byte, error) {
	if c.frames == nil && (!c.raw || c.offset == 0 && c.count == c.expected) {
		return pcm, nil
	}
	if c.offset < 0 || c.count <= 0 || c.offset+c.count > len(pcm)/2 {
		return nil, pb.ErrInvalid
	}
	return pcm[c.offset*2 : (c.offset+c.count)*2], nil
}

func (s Chunks) read(ctx context.Context, uid string, c chunk) ([]byte, error) {
	o := c.obj
	data, err := s.payload(ctx, uid, c, pb.Limit)
	if err != nil {
		return nil, err
	}
	if c.raw || c.frames != nil {
		rate, e := strconv.Atoi(o.Metadata["record_sample_rate"])
		if c.raw {
			if checksum(data) != o.Metadata["sha256"] {
				return nil, pb.ErrInvalid
			}
			rate, e = strconv.Atoi(o.Metadata["sample_rate"])
			if e == nil {
				data, e = s.capture(ctx, data, c, rate)
			}
		} else if checksum(data) != o.Metadata["pcm_sha256"] {
			return nil, pb.ErrInvalid
		}
		if e != nil {
			return nil, e
		}
		return resample(data, rate, c.expected)
	}
	if sr := o.Metadata["record_sample_rate"]; sr != "" && sr != "16000" {
		return nil, errRetry
	}
	if strings.HasSuffix(strings.TrimSuffix(o.Name, ".enc"), ".opus") {
		return s.decodeOpus(data)
	}
	return data[:len(data)-len(data)%2], nil
}

func (s Chunks) open(uid string, data []byte) ([]byte, error) {
	if s.Codec == nil {
		return nil, errRetry
	}
	var plain []byte
	for len(data) > 0 {
		part, n, err := s.Codec.OpenAudioChunk(uid, data)
		if err != nil || n <= 0 || n > len(data) {
			return nil, pb.ErrInvalid
		}
		plain = append(plain, part...)
		data = data[n:]
	}
	return plain, nil
}

func (s Chunks) decodeOpus(data []byte) (pcm []byte, err error) {
	if len(data) < 8 || s.Opus == nil {
		return nil, errRetry
	}
	packets, size := binary.LittleEndian.Uint32(data), int(binary.LittleEndian.Uint32(data[4:]))
	data = data[8:]
	decoder, err := s.Opus(pb.Rate)
	if err != nil {
		return nil, err
	}
	defer func() {
		if decoder.Close() != nil {
			pcm, err = nil, pb.ErrInvalid
		}
	}()
	for range packets {
		if len(data) < 2 {
			return nil, pb.ErrInvalid
		}
		n := int(binary.LittleEndian.Uint16(data))
		data = data[2:]
		if n == 0 || n > len(data) {
			return nil, pb.ErrInvalid
		}
		pcm, err = decoder.Decode(pcm, data[:n])
		if err != nil || len(pcm) > pb.Limit {
			return nil, pb.ErrInvalid
		}
		data = data[n:]
	}
	if len(data) > 0 || size > len(pcm) || size%2 != 0 || len(pcm) == 0 {
		return nil, pb.ErrInvalid
	}
	if size > 0 {
		pcm = pcm[:size]
	}
	return pcm, nil
}
