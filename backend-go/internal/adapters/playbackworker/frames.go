package playbackworker

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"math"
	"net/http"
	"strconv"
	"strings"

	gcs "google.golang.org/api/storage/v1"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

const frameSchema = "audio_frames_v1"

// maxManifest bounds the stored object and, separately, its decompressed JSON.
const maxManifest = 4 << 20

type mediaRef struct {
	Bucket     string `json:"bucket"`
	Path       string `json:"path"`
	Generation string `json:"generation"`
	SHA        string `json:"sha256"`
}

type receipt struct {
	mediaRef
	Manifest string `json:"manifest_path"`
	Version  string `json:"manifest_generation"`
	Digest   string `json:"manifest_sha256"`
	PCM      string `json:"pcm_sha256"`
	Rate     int    `json:"sample_rate"`
	Samples  int    `json:"samples"`
}

type frame struct {
	Start    *float64 `json:"start"`
	Sequence *int64   `json:"sequence"`
	Samples  *int     `json:"samples"`
	Gap      *bool    `json:"gap_before"`
	Offset   *int     `json:"byte_offset"`
	Bytes    int      `json:"bytes"`
	SHA      string   `json:"sha256"`
}

type frameTable struct {
	Schema  string   `json:"schema"`
	Media   mediaRef `json:"media"`
	Capture struct {
		Rate   json.Number `json:"sample_rate"`
		Schema string      `json:"frame_schema"`
	} `json:"capture"`
	Frames []frame `json:"frames"`
}

func checksum(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func (s Chunks) object(ctx context.Context, bucket, path string, gen int64) (*gcs.Object, error) {
	call := s.Objects.Get(bucket, path)
	if gen > 0 {
		call.IfGenerationMatch(gen)
	}
	o, err := call.Context(ctx).Do()
	if status(err, http.StatusPreconditionFailed) {
		return nil, ErrChanged
	}
	if err != nil {
		return nil, err
	}
	if o.Name != path || o.Generation <= 0 || gen > 0 && gen != o.Generation {
		return nil, ErrChanged
	}
	return o, nil
}

// plainManifest undoes the encoding the writer named in object metadata. Digests cover the plain JSON.
func plainManifest(data []byte, metadata map[string]string) ([]byte, error) {
	encoding, encoded := metadata["manifest_encoding"]
	if !encoded {
		return data, nil
	}
	if encoding != "gzip" {
		return nil, pb.ErrInvalid
	}
	source := bytes.NewReader(data)
	stream, err := gzip.NewReader(source)
	if err != nil {
		return nil, pb.ErrInvalid
	}
	stream.Multistream(false)
	plain, err := io.ReadAll(io.LimitReader(stream, maxManifest+1))
	if err != nil || len(plain) > maxManifest || source.Len() != 0 {
		return nil, pb.ErrInvalid
	}
	return plain, nil
}

func (s Chunks) table(ctx context.Context, uid, rid string, r receipt, listed *gcs.Object, framed bool) ([]frame, error) {
	if !strings.HasPrefix(r.Manifest, "audio-outbox/"+uid+"/"+rid+"/") || !strings.HasPrefix(r.Path, "raw-live/"+uid+"/"+rid+"/") || r.Rate <= 0 || r.Rate > 384000 {
		return nil, pb.ErrInvalid
	}
	var gen int64
	if r.Version != "" {
		n, err := strconv.ParseInt(r.Version, 10, 64)
		if err != nil || n <= 0 || r.Digest == "" {
			return nil, pb.ErrInvalid
		}
		gen = n
	}
	if listed == nil {
		o, err := s.object(ctx, r.Bucket, r.Manifest, gen)
		if err != nil {
			return nil, err
		}
		listed = o
	}
	if listed.Name != r.Manifest || listed.Size > maxManifest || listed.Generation <= 0 {
		return nil, pb.ErrInvalid
	}
	data, err := s.payload(ctx, uid, chunk{obj: listed, bucket: r.Bucket}, maxManifest)
	if err != nil {
		return nil, err
	}
	if data, err = plainManifest(data, listed.Metadata); err != nil {
		return nil, err
	}
	digest := checksum(data)
	if digest != listed.Metadata["sha256"] || r.Digest != "" && digest != r.Digest {
		return nil, ErrChanged
	}
	var m frameTable
	if json.Unmarshal(data, &m) != nil || m.Schema != "audio_custody_v1" || m.Media != r.mediaRef || framed && m.Capture.Schema != frameSchema || m.Capture.Rate.String() != strconv.Itoa(r.Rate) || len(m.Frames) == 0 || len(m.Frames) > 4096 {
		return nil, pb.ErrInvalid
	}
	return m.Frames, nil
}

// audioop.ratecv emits sample zero and only interpolates up to the last input sample.
func rendition(n, rate int) int {
	if n == 0 {
		return 0
	}
	return (n-1)*pb.Rate/rate + 1
}

func closeSample(a, b float64) bool {
	return math.Abs(a-b) <= 2*max(math.Nextafter(a, math.Inf(1))-a, math.Nextafter(b, math.Inf(1))-b)
}

func (f frame) invalid(framed, streaming bool, total int) bool {
	return f.Start == nil || f.Sequence == nil || f.Gap == nil || f.Samples == nil || *f.Start < 0 || *f.Start >= 1e11 || *f.Samples < 0 || *f.Samples > math.MaxInt/pb.Rate-total || framed && *f.Samples == 0 || !streaming && *f.Samples > pb.Limit/2-total
}

func (f frame) follows(previous int64, end float64) bool {
	delta := *f.Start - end
	return *f.Sequence > previous && delta >= -0.001 && *f.Gap == (math.Abs(delta) > 0.002)
}

func frameEntries(c chunk, frames []frame, rate int, framed bool, gaps, samples int) ([]chunk, error) {
	var entries []chunk
	var previous int64
	var end float64
	total, missing := 0, 0
	for i, f := range frames {
		if f.invalid(framed, c.streaming, total) {
			return nil, pb.ErrInvalid
		}
		start, n := *f.Start, *f.Samples
		if i > 0 && !f.follows(previous, end) {
			return nil, pb.ErrInvalid
		}
		previous, end = *f.Sequence, start+float64(n)/float64(rate)
		if *f.Gap {
			missing++
		}
		if n == 0 {
			missing++
			continue
		}
		offset := rendition(total, rate)
		total += n
		count := rendition(total, rate) - offset
		if len(entries) > 0 && !*f.Gap && closeSample(start, entries[len(entries)-1].until) {
			last := &entries[len(entries)-1]
			last.count += count
			last.until = end
			last.span["samples"] = int64(last.count)
			continue
		}
		c.stamp, c.until, c.offset, c.count = start, end, offset, count
		c.span = doc{"start": start, "samples": int64(count), "sample_rate": int64(pb.Rate)}
		entries = append(entries, c)
	}
	if gaps >= 0 && missing != gaps || samples >= 0 && samples != total {
		return nil, pb.ErrInvalid
	}
	if !c.streaming && rendition(total, rate) > pb.Limit/2 {
		return nil, pb.ErrInvalid
	}
	for i := range entries {
		entries[i].frames = frames
		entries[i].expected = rendition(total, rate)
	}
	return entries, nil
}

func (s Chunks) projectedFrames(ctx context.Context, uid, rid string, c chunk) ([]chunk, error) {
	var r receipt
	m := c.obj.Metadata
	if json.Unmarshal([]byte(m["framed_receipt"]), &r) != nil || r.Bucket == "" || r.Bucket != s.Buckets(uid)[0] && r.Bucket != s.Regional || r.Version == "" || r.PCM == "" || m["pcm_sha256"] != r.PCM || m["record_sample_rate"] != strconv.Itoa(r.Rate) || r.Samples <= 0 {
		return nil, pb.ErrInvalid
	}
	frames, err := s.table(ctx, uid, rid, r, nil, true)
	if err != nil {
		return nil, err
	}
	c.streaming = s.streaming
	return frameEntries(c, frames, r.Rate, true, -1, r.Samples)
}
