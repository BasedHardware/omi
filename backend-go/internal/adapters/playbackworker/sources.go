package playbackworker

import (
	"cmp"
	"context"
	"math"
	"slices"
	"strconv"
	"strings"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Decoder is one private-cloud Opus stream, supplied by opusdec.NewOpus.
type Decoder interface {
	Decode([]byte, []byte) ([]byte, error)
	Close() error
}

// Chunks reads generation-pinned projections and committed raw capture packs.
// Buckets returns the primary followed by any derived bucket for this owner.
type Chunks struct {
	// Only Inline streams through private scratch. Encoder jobs keep all
	// existing inventory, decoded-size and manifest bounds.
	streaming     bool
	Objects       *gcs.ObjectsService
	Docs          *docstore.Store
	Regional      string
	AAC           bool
	DisableGapped bool
	ListRegional  bool
	Lookups       *Lookups
	Buckets       func(string) []string
	RawEnabled    func(string) bool
	Codec         *crypt.Codec
	Opus          func(int) (Decoder, error)
}

type chunk struct {
	streaming               bool
	obj                     *gcs.Object
	bucket                  string
	stamp, legacy           float64
	span                    doc
	raw                     bool
	offset, count, expected int
	until                   float64
	frames                  []frame
}

func parsed(v string) (float64, bool) {
	n, err := strconv.ParseFloat(v, 64)
	return n, err == nil && n >= 0 && n < 1e11
}
func metadata(m map[string]string) doc {
	start, ok := parsed(m["v2_start"])
	samples, e := strconv.ParseInt(m["v2_samples"], 10, 64)
	rate, r := strconv.ParseInt(m["v2_sample_rate"], 10, 64)
	if !ok || e != nil || r != nil || samples <= 0 || rate <= 0 {
		return nil
	}
	span := doc{"start": start, "samples": samples, "sample_rate": rate}
	if wall, ok := parsed(m["v2_playback_start"]); ok && wall <= start {
		span["playback_start"] = wall
	}
	return span
}
func projection(bucket, prefix string, o *gcs.Object) (chunk, bool) {
	name, ok := strings.CutPrefix(o.Name, prefix)
	if !ok || strings.Contains(name, "/") {
		return chunk{}, false
	}
	for _, ext := range []string{".batch.enc", ".batch.bin", ".opus.enc", ".opus", ".enc", ".bin"} {
		base, found := strings.CutSuffix(name, ext)
		if !found {
			continue
		}
		if strings.HasPrefix(ext, ".batch.") {
			base, _, _ = strings.Cut(base, "-")
		}
		stamp, valid := parsed(base)
		if !valid {
			return chunk{}, false
		}
		c := chunk{obj: o, bucket: bucket, stamp: stamp, legacy: stamp, span: metadata(o.Metadata)}
		if n, ok := pb.Number(c.span["start"]); ok {
			c.stamp = n
		}
		return c, true
	}
	return chunk{}, false
}

func (s Chunks) list(ctx context.Context, bucket, prefix string) ([]*gcs.Object, error) {
	var out []*gcs.Object
	query := s.Objects.List(bucket).Prefix(prefix).MaxResults(1000)
	for pageNumber := 0; s.streaming || pageNumber < 12; pageNumber++ {
		page, err := query.Context(ctx).Do()
		if err != nil {
			return nil, err
		}
		out = append(out, page.Items...)
		if !s.streaming && len(out) > 10000 {
			return nil, errRetry
		}
		if page.NextPageToken == "" {
			return out, nil
		}
		query.PageToken(page.NextPageToken)
	}
	return nil, errRetry
}

func (s Chunks) inventory(ctx context.Context, uid, rid string) ([]chunk, error) {
	if !pb.ID(uid) || !pb.ID(rid) || s.Objects == nil || s.Buckets == nil || s.RawEnabled == nil {
		return nil, errRetry
	}
	buckets := s.Buckets(uid)
	if len(buckets) == 0 {
		return nil, errRetry
	}
	prefix := "chunks/" + uid + "/" + rid + "/"
	items, err := s.projections(ctx, buckets, prefix, uid, rid)
	if err != nil {
		return nil, err
	}
	if s.RawEnabled(uid) {
		rows, err := s.rawInventory(ctx, buckets[0], uid, rid)
		if err != nil {
			return nil, err
		}
		items, err = s.uncovered(rows, items)
		if err != nil {
			return nil, err
		}
	}
	slices.SortStableFunc(items, func(a, b chunk) int { return cmp.Compare(a.stamp, b.stamp) })
	return items, nil
}

func nullable(s string) any {
	if s == "" {
		return nil
	}
	return s
}

func (c chunk) identity(primary string) doc {
	o := c.obj
	if o.Size > pb.Limit {
		return nil
	}
	d := doc{"path": o.Name, "generation": o.Generation, "timestamp": c.stamp, "size": int64(o.Size), "bucket": nil, "span": nil, "md5_hash": nil, "crc32c": nil}
	if c.bucket != primary {
		d["bucket"] = c.bucket
	}
	if c.span != nil {
		d["span"] = c.span
	}
	if !c.raw {
		d["md5_hash"], d["crc32c"] = nullable(o.Md5Hash), nullable(o.Crc32c)
	} else if c.frames == nil && (c.stamp != c.legacy || c.count != rawSamples(c.obj)) {
		d["raw_source_start"] = c.legacy
	}
	return d
}
func matches(parts []chunk, primary, expected string) bool {
	if len(parts) == 0 {
		return false
	}
	entries := make([]any, len(parts))
	for i, c := range parts {
		entries[i] = c.identity(primary)
	}
	hash, err := digest(doc{"format": "mp3-48k-16khz-gapfill-v1", "chunks": entries})
	return err == nil && hash == expected
}
func (c chunk) end() float64 {
	n, _ := pb.Number(c.span["samples"])
	rate, _ := pb.Number(c.span["sample_rate"])
	return c.stamp + n/rate
}

func byTime(a, b chunk) int {
	return cmp.Or(cmp.Compare(a.stamp, b.stamp), cmp.Compare(a.obj.Name, b.obj.Name))
}
func group(parts []chunk, primary, expected string) []chunk {
	slices.SortStableFunc(parts, byTime)
	if matches(parts, primary, expected) {
		return parts
	}
	spans := !slices.ContainsFunc(parts, func(c chunk) bool { return c.span == nil })
	first := 0
	for i := 1; i < len(parts); i++ {
		if parts[i].stamp-parts[i-1].stamp > 90 || spans && math.Abs(parts[i].stamp-parts[i-1].end()) > 0.001 {
			if matches(parts[first:i], primary, expected) {
				return parts[first:i]
			}
			first = i
		}
	}
	if matches(parts[first:], primary, expected) {
		return parts[first:]
	}
	return nil
}

func selectParts(items []chunk, file doc, primary string) ([]chunk, error) {
	times, err := pb.Timestamps(file)
	if err != nil {
		return nil, err
	}
	expected := pb.Text(file["source_fingerprint"])
	if file["source_fingerprint"] != nil && expected == "" && file["source_fingerprint"] != "" {
		return nil, pb.ErrInvalid
	}
	wanted := map[float64]bool{}
	for _, t := range times {
		wanted[t] = true
	}
	var selected, legacy []chunk
	for _, c := range items {
		if wanted[c.stamp] {
			selected = append(selected, c)
		}
		if !c.raw && wanted[c.legacy] {
			c.stamp = c.legacy
			legacy = append(legacy, c)
		}
	}
	if expected == "" {
		return unstamped(selected, legacy, len(wanted))
	}
	if matches(selected, primary, expected) {
		return selected, nil
	}
	if found := group(selected, primary, expected); len(found) > 0 {
		return found, nil
	}
	slices.SortStableFunc(legacy, byTime)
	if matches(legacy, primary, expected) {
		return legacy, nil
	}
	return nil, ErrChanged
}

// PCM reassembles one file on its capture clock. V3 clipping happens later.
func (s Chunks) PCM(ctx context.Context, uid string, p pb.Part) ([]byte, error) {
	items, err := s.inventory(ctx, uid, p.Recording)
	if err != nil {
		return nil, err
	}
	parts, err := selectParts(items, p.File, s.Buckets(uid)[0])
	if err != nil {
		return nil, err
	}
	spans := !slices.ContainsFunc(parts, func(c chunk) bool { return c.span == nil })
	var out []byte
	var cursor float64
	var last *gcs.Object
	var decoded []byte
	for _, c := range parts {
		if last != c.obj {
			decoded, err = s.read(ctx, uid, c)
			if err != nil {
				return nil, err
			}
			last = c.obj
		}
		pcm, e := fragment(decoded, c)
		if e != nil {
			return nil, e
		}
		start := c.stamp
		if spans {
			start, _ = pb.Number(c.span["start"])
		}
		if len(out) == 0 {
			cursor = start
		}
		out, cursor, err = pb.Join(out, pcm, cursor, start, spans)
		if err != nil {
			return nil, err
		}
	}
	if len(out) == 0 {
		return nil, pb.ErrMissing
	}
	return out, nil
}

// Validate uses a fresh full listing after encoding and before object creation.
func (s Chunks) Validate(ctx context.Context, uid string, parts []pb.Part) error {
	seen := map[string][]chunk{}
	for _, p := range parts {
		if pb.Text(p.File["source_fingerprint"]) == "" {
			continue
		}
		items, ok := seen[p.Recording]
		if !ok {
			var err error
			items, err = s.inventory(ctx, uid, p.Recording)
			if err != nil {
				return err
			}
			seen[p.Recording] = items
		}
		if _, err := selectParts(items, p.File, s.Buckets(uid)[0]); err != nil {
			return err
		}
	}
	return nil
}

func (s Chunks) projections(ctx context.Context, buckets []string, prefix, uid, rid string) ([]chunk, error) {
	var items []chunk
	seen := map[string]int{}
	for _, bucket := range buckets {
		rows, err := s.list(ctx, bucket, prefix)
		if err != nil {
			return nil, err
		}
		for _, o := range rows {
			c, ok := projection(bucket, prefix, o)
			if !ok {
				continue
			}
			if o.Generation <= 0 {
				return nil, errRetry
			}
			if i, found := seen[o.Name]; found {
				items[i] = c
				continue
			}
			seen[o.Name] = len(items)
			items = append(items, c)
		}
	}
	return s.expand(ctx, uid, rid, items)
}
func (s Chunks) expand(ctx context.Context, uid, rid string, items []chunk) ([]chunk, error) {
	var out []chunk
	for _, c := range items {
		if _, ok := c.obj.Metadata["framed_receipt"]; !ok {
			out = append(out, c)
			continue
		}
		entries, e := s.projectedFrames(ctx, uid, rid, c)
		if e != nil {
			return nil, e
		}
		out = append(out, entries...)
		if !s.streaming && len(out) > 10000 {
			return nil, errRetry
		}
	}
	return out, nil
}

func unstamped(selected, legacy []chunk, count int) ([]chunk, error) {
	if len(selected) == 0 {
		selected = legacy
	}
	if len(selected) == 0 || len(selected) < count {
		return nil, pb.ErrMissing
	}
	if len(selected) > count {
		return nil, errRetry
	}
	slices.SortStableFunc(selected, byTime)
	for i := 1; i < len(selected); i++ {
		if selected[i-1].stamp == selected[i].stamp {
			return nil, errRetry
		}
	}
	return selected, nil
}
