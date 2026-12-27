package playbackworker

import (
	"context"
	"encoding/binary"
	"errors"
	"io"
	"net/http"
	"slices"
	"strconv"
	"strings"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Original decodes one verified phone WAL without a playback projection.
func (s Chunks) Original(data []byte) ([]byte, error) { return s.wal(data, nil, pb.Rate) }

// Inline follows the download endpoint's best-effort merge. Missing individual
// chunks leave gaps. A stored batch contributes once at its own timestamp.
func (s Chunks) Inline(ctx context.Context, c apix.Call, id string, requested []any) ([]byte, error) {
	uid := c.Tenant()
	items, err := s.inlineInventory(ctx, uid, id)
	if err != nil {
		return nil, err
	}
	stamps := make([]float64, len(requested))
	wanted := map[float64]bool{}
	for i, v := range requested {
		n, ok := pb.Number(v)
		if !ok {
			return nil, pb.ErrInvalid
		}
		stamps[i] = n
		wanted[n] = true
	}
	raw := map[float64]chunk{}
	aliases := map[float64]float64{}
	spans := map[float64]float64{}
	for _, item := range items {
		if item.legacy != item.stamp && !wanted[item.stamp] && !item.raw {
			aliases[item.legacy] = item.stamp
		}
		if item.raw || item.frames != nil {
			raw[item.stamp] = item
		}
		if item.span != nil {
			spans[item.stamp], _ = pb.Number(item.span["start"])
		}
	}
	for i, t := range stamps {
		if v, ok := aliases[t]; ok {
			stamps[i] = v
		}
	}
	slices.Sort(stamps)
	byBatch, err := batches(items, stamps)
	if err != nil {
		return nil, err
	}
	return s.inlineParts(ctx, c, id, items, stamps, raw, byBatch, spans)
}

func (s Chunks) inlineFragment(ctx context.Context, uid string, item chunk, cached map[*gcs.Object][]byte, size *int) []byte {
	blob, found := cached[item.obj]
	if !found {
		var err error
		blob, err = s.read(ctx, uid, item)
		if err != nil {
			return nil
		}
		cached[item.obj] = blob
		*size += len(blob)
	}
	data, err := fragment(blob, item)
	if err != nil {
		return nil
	}
	return data
}

func (s Chunks) inlineParts(ctx context.Context, c apix.Call, id string, items []chunk, stamps []float64, raw, byBatch map[float64]chunk, spans map[float64]float64) ([]byte, error) {
	uid := c.Tenant()
	results := map[float64][]byte{}
	cached := map[*gcs.Object][]byte{}
	size := 0
	for _, t := range stamps {
		if e := c.Err(); e != nil {
			return nil, e
		}
		if _, done := results[t]; done {
			continue
		}
		var data []byte
		if item, ok := raw[t]; ok {
			data = s.inlineFragment(ctx, c.Tenant(), item, cached, &size)
		} else if batch, ok := byBatch[pb.Round(t)]; ok {
			t = batch.stamp
			if _, done := results[t]; done {
				continue
			}
			data, _ = s.inlineBlob(ctx, uid, batch)
			size += len(data)
		} else {
			data = s.individual(ctx, items, uid, id, t)
			size += len(data)
		}
		if size > pb.Limit {
			return nil, pb.ErrInvalid
		}
		if data != nil {
			results[t] = data
		}
	}
	return mergeInline(stamps, results, spans)
}

func mergeInline(stamps []float64, results map[float64][]byte, spans map[float64]float64) ([]byte, error) {
	if len(results) == 0 || len(stamps) == 0 {
		return nil, nil
	}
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
	var out []byte
	for _, t := range stamps {
		if data, ok := results[t]; ok {
			var err error
			start := t
			if stamped {
				start = spans[t]
			}
			out, cursor, err = pb.Join(out, data, cursor, start, stamped)
			if err != nil {
				return nil, err
			}
		}
	}
	return out, nil
}

func batches(items []chunk, stamps []float64) (map[float64]chunk, error) {
	result := map[float64]chunk{}
	for _, item := range items {
		if item.raw || !strings.Contains(item.obj.Name, ".batch.") {
			continue
		}
		name := item.obj.Name[strings.LastIndexByte(item.obj.Name, '/')+1:]
		base, _, _ := strings.Cut(name, ".batch.")
		_, end, ranged := strings.Cut(base, "-")
		last := item.legacy
		if ranged {
			n, ok := parsed(end)
			if !ok {
				return nil, pb.ErrInvalid
			}
			last = n
		}
		for _, stamp := range stamps {
			n := pb.Round(stamp)
			if n >= item.legacy && n <= last {
				result[n] = item
			}
		}
	}
	return result, nil
}

func (s Chunks) individual(ctx context.Context, items []chunk, uid, id string, t float64) []byte {
	prefix := "chunks/" + uid + "/" + id + "/" + strconv.FormatFloat(t, 'f', 3, 64)
	for _, ext := range []string{".opus.enc", ".enc", ".opus", ".bin"} {
		candidate := chunk{bucket: s.Buckets(uid)[0], obj: &gcs.Object{Name: prefix + ext}}
		found := false
		for _, item := range items {
			if item.raw || strings.Contains(item.obj.Name, ".batch.") {
				continue
			}
			if item.obj.Name == prefix+ext {
				candidate = item
				break
			}
			if !found && item.stamp == t && strings.HasSuffix(item.obj.Name, ext) && (ext != ".enc" || !strings.HasSuffix(item.obj.Name, ".opus.enc")) {
				candidate = item
				found = true
			}
		}
		if data, done := s.inlineBlob(ctx, uid, candidate); done {
			return data
		}
	}
	return nil
}

// A missing object or bad decode permits the next extension. Other
// download failures end this timestamp's job, leaving the remaining jobs live.
func (s Chunks) inlineBlob(ctx context.Context, uid string, item chunk) ([]byte, bool) {
	path := item.obj.Name
	get := s.Objects.Get(item.bucket, path)
	pinned := s.RawEnabled(uid) && item.obj.Generation > 0 && item.obj.Metageneration > 0 && (item.span == nil || item.obj.Metadata["pcm_sha256"] == "")
	if pinned {
		get.IfGenerationMatch(item.obj.Generation).IfMetagenerationMatch(item.obj.Metageneration)
	}
	resp, err := get.Context(ctx).Download()
	if err != nil {
		if pinned && (status(err, http.StatusPreconditionFailed) || status(err, http.StatusNotFound)) {
			item.obj = &gcs.Object{Name: path}
			return s.inlineBlob(ctx, uid, item)
		}
		if buckets := s.Buckets(uid); status(err, http.StatusNotFound) && len(buckets) > 1 && item.bucket == buckets[0] {
			item.bucket = buckets[1]
			return s.inlineBlob(ctx, uid, item)
		}
		return nil, !status(err, http.StatusNotFound)
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, pb.Limit+1))
	if e := resp.Body.Close(); e != nil || err != nil || len(data) > pb.Limit {
		return nil, true
	}
	if strings.HasSuffix(path, ".enc") {
		data, err = s.open(uid, data)
		if err != nil {
			return nil, false
		}
	}
	if strings.HasSuffix(strings.TrimSuffix(path, ".enc"), ".opus") {
		data, err = s.inlineOpus(data)
		if err != nil {
			return nil, false
		}
	}
	return data[:len(data)-len(data)%2], true
}

// Inline playback retains filename timestamps unless the listing includes
// raw fragments. In either case span starts control overlap trimming.
func (s Chunks) inlineInventory(ctx context.Context, uid, id string) ([]chunk, error) {
	if !pb.ID(uid) || !pb.ID(id) {
		return nil, pb.ErrInvalid
	}
	buckets := s.Buckets(uid)
	items, err := s.projections(ctx, buckets, "chunks/"+uid+"/"+id+"/", uid, id)
	if err != nil {
		return nil, err
	}
	if s.RawEnabled(uid) {
		rows, e := s.rawInventory(ctx, buckets[0], uid, id)
		if e == nil {
			combined, e := uncovered(rows, items)
			if e == nil && len(combined) > len(items) {
				slices.SortStableFunc(combined, byTime)
				return combined, nil
			}
		}
	}
	for i, c := range items {
		if c.frames == nil {
			items[i].stamp = c.legacy
		}
	}
	slices.SortStableFunc(items, byTime)
	return items, nil
}

// Inline downloads decode the declared number of 20 ms packets. The saved
// PCM length only trims padding, and alignment happens after trimming.
func (s Chunks) inlineOpus(data []byte) (pcm []byte, err error) {
	if len(data) < 8 || s.Opus == nil {
		return nil, pb.ErrInvalid
	}
	count := binary.LittleEndian.Uint32(data)
	size := int(binary.LittleEndian.Uint32(data[4:]))
	data = data[8:]
	decoder, err := s.Opus(pb.Rate)
	if err != nil {
		return nil, err
	}
	defer func() { err = errors.Join(err, decoder.Close()) }()
	pcm = []byte{}
	const frameBytes = pb.Rate * 2 / 50
	for range count {
		if len(data) < 2 {
			return nil, pb.ErrInvalid
		}
		n := int(binary.LittleEndian.Uint16(data))
		data = data[2:]
		if n > len(data) {
			return nil, pb.ErrInvalid
		}
		before := len(pcm)
		pcm, err = decoder.Decode(pcm, data[:n])
		if err != nil || len(pcm) > pb.Limit {
			return nil, pb.ErrInvalid
		}
		if n == 0 && len(pcm)-before > frameBytes {
			// Empty packets request one frame of loss concealment.
			pcm = pcm[:before+frameBytes]
		}
		if len(pcm)-before > frameBytes {
			return nil, pb.ErrInvalid
		}
		data = data[n:]
	}
	if size > 0 && size < len(pcm) {
		pcm = pcm[:size]
	}
	return pcm, nil
}
