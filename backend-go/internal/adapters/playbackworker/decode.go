package playbackworker

import (
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"math"
	"net/http"
	"slices"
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
func uncovered(bucket string, rows []*gcs.Object, items []chunk) ([]chunk, error) {
	slices.SortStableFunc(rows, func(a, b *gcs.Object) int { return cmp.Compare(a.TimeCreated, b.TimeCreated) })
	for _, o := range rows {
		m := o.Metadata
		if m["clock_source"] == "arrival_estimate" {
			continue
		}
		start, ok := parsed(m["capture_start"])
		count := rawSamples(o)
		if !ok || count <= 0 || o.Generation <= 0 || m["gap_count"] != "0" || m["frame_schema"] != "" || m["channels"] != "1" || m["codec"] != "pcm16" || m["sample_rate"] != "16000" || m["source_layout"] != "" && m["source_layout"] != "mono" {
			return nil, errRetry
		}
		a := math.RoundToEven(start * pb.Rate)
		b := a + float64(count)
		var cuts []pb.Interval
		for _, c := range items {
			if c.span != nil {
				cuts = append(cuts, pb.Interval{Left: math.RoundToEven(c.stamp * pb.Rate), Right: math.RoundToEven(c.end() * pb.Rate)})
			} else if c.stamp >= start && c.stamp < start+float64(count)/pb.Rate {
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
			items = append(items, chunk{obj: o, bucket: bucket, raw: true, stamp: stamp, legacy: start, offset: int(window.Left - a), count: n,
				span: doc{"start": stamp, "samples": int64(n), "sample_rate": int64(pb.Rate)}})
		}
	}
	return items, nil
}

func (s Chunks) read(ctx context.Context, uid string, c chunk) ([]byte, error) {
	o := c.obj
	if o.Size > pb.Limit || o.Size == 0 {
		return nil, pb.ErrInvalid
	}
	data, err := download(ctx, s.Objects, c.bucket, o.Name, o.Generation, pb.Limit)
	if status(err, http.StatusPreconditionFailed) {
		return nil, ErrChanged
	}
	if err != nil {
		return nil, err
	}
	if len(data) != int(o.Size) {
		return nil, errRetry
	}
	if strings.HasSuffix(o.Name, ".enc") || o.Metadata["encrypted"] == "true" {
		data, err = s.open(uid, data)
		if err != nil {
			return nil, err
		}
	}
	if c.raw {
		sum := sha256.Sum256(data)
		if hex.EncodeToString(sum[:]) != o.Metadata["sha256"] || len(data) != 2*rawSamples(o) || c.offset < 0 || c.count <= 0 || c.offset+c.count > len(data)/2 {
			return nil, pb.ErrInvalid
		}
		return data[c.offset*2 : (c.offset+c.count)*2], nil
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
