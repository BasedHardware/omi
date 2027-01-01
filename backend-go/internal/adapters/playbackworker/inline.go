package playbackworker

import (
	"context"
	"errors"
	"io"
	"net/http"
	"os/exec"
	"slices"
	"strconv"
	"strings"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Original decodes one verified phone WAL without a playback projection.
func (s Chunks) Original(data []byte) ([]byte, error) { return s.wal(data, nil, pb.Rate) }

// Inline follows the download endpoint's best-effort merge. Missing individual
// chunks leave gaps. A stored batch contributes once at its own timestamp.
func (s Chunks) Inline(ctx context.Context, c apix.Call, id string, requested []any) (io.ReadCloser, int64, error) {
	s.streaming = true
	uid := c.Tenant()
	items, err := s.inlineInventory(ctx, uid, id)
	if err != nil {
		return nil, 0, err
	}
	stamps := make([]float64, len(requested))
	wanted := map[float64]bool{}
	for i, v := range requested {
		n, ok := pb.Number(v)
		if !ok {
			return nil, 0, pb.ErrInvalid
		}
		stamps[i] = n
		wanted[n] = true
	}
	raw, spans := resolveInline(items, stamps, wanted)
	if err = checkDecoder(stamps, raw); err != nil {
		return nil, 0, err
	}
	byBatch, err := batches(items, stamps)
	if err != nil {
		return nil, 0, err
	}
	spool, err := openSpool()
	if err != nil {
		return nil, 0, err
	}
	results, err := s.inlineParts(ctx, c, id, items, stamps, raw, byBatch, spool)
	if err != nil || len(results) == 0 {
		return nil, 0, errors.Join(err, spool.Close())
	}
	return spool.merge(stamps, results, spans)
}

// Resolve legacy timestamps before sorting and checking codec requirements.
func resolveInline(items []chunk, stamps []float64, wanted map[float64]bool) (map[float64]chunk, map[float64]float64) {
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
	return raw, spans
}

func checkDecoder(stamps []float64, raw map[float64]chunk) error {
	for _, t := range stamps {
		if item, ok := raw[t]; ok && item.obj.Metadata["codec"] == "flac" {
			if _, err := exec.LookPath("ffmpeg"); err != nil {
				return synchttp.ErrFLACUnavailable
			}
			break
		}
	}
	return nil
}

func (s Chunks) inlineParts(ctx context.Context, c apix.Call, id string, items []chunk, stamps []float64, raw, byBatch map[float64]chunk, spool *pcmSpool) (map[float64]segment, error) {
	results := map[float64]segment{}
	cached := map[*gcs.Object]segment{}
	for _, t := range stamps {
		if e := c.Err(); e != nil {
			return nil, e
		}
		if _, done := results[t]; done {
			continue
		}
		var data segment
		if item, ok := raw[t]; ok {
			blob, found := cached[item.obj]
			if !found {
				blob = s.inlinePack(ctx, c.Tenant(), item, spool)
				cached[item.obj] = blob
			}
			data = blob.fragment(item)
		} else if batch, ok := byBatch[pb.Round(t)]; ok {
			t = batch.stamp
			if _, done := results[t]; done {
				continue
			}
			data, _ = s.inlineBlob(ctx, c.Tenant(), batch, spool)
		} else {
			data = s.individual(ctx, items, c.Tenant(), id, t, spool)
		}
		if spool.err != nil {
			return nil, spool.err
		}
		if data.size > 0 {
			results[t] = data
		}
	}
	return results, ctx.Err()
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

func (s Chunks) individual(ctx context.Context, items []chunk, uid, id string, t float64, spool *pcmSpool) segment {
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
		if data, done := s.inlineBlob(ctx, uid, candidate, spool); done {
			return data
		}
	}
	return segment{}
}

// Separate transport failures from codec errors while decoding the body.
type chunkDownload struct {
	io.Reader
	failed bool
}

func (d *chunkDownload) Read(b []byte) (int, error) {
	n, err := d.Reader.Read(b)
	if err != nil && !errors.Is(err, io.EOF) {
		d.failed = true
	}
	return n, err
}

// A missing object or bad decode permits the next extension. Other
// download failures end this timestamp's job, leaving the remaining jobs live.
func (s Chunks) inlineBlob(ctx context.Context, uid string, item chunk, spool *pcmSpool) (segment, bool) {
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
			return s.inlineBlob(ctx, uid, item, spool)
		}
		if buckets := s.Buckets(uid); status(err, http.StatusNotFound) && len(buckets) > 1 && item.bucket == buckets[0] {
			item.bucket = buckets[1]
			return s.inlineBlob(ctx, uid, item, spool)
		}
		return segment{}, !status(err, http.StatusNotFound)
	}
	download := &chunkDownload{Reader: resp.Body}
	var source io.Reader = download
	if strings.HasSuffix(path, ".enc") {
		source = s.decrypted(source, uid)
	}
	start := spool.end
	if strings.HasSuffix(strings.TrimSuffix(path, ".enc"), ".opus") {
		err = s.inlineOpus(source, spool)
	} else {
		_, err = io.CopyBuffer(spool, source, spool.buf)
	}
	if closeErr := resp.Body.Close(); closeErr != nil || err != nil {
		return segment{}, closeErr != nil || download.failed || spool.err != nil
	}
	n := spool.end - start
	return segment{start, n - n%2}, true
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
			combined, e := s.uncovered(rows, items)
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
