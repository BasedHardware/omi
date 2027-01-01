package playbackworker

import (
	"cmp"
	"context"
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Only published routes prove regional custody. Never infer a route from a bucket listing.
func (s Chunks) routes(ctx context.Context, uid, rid string) ([]receipt, error) {
	if s.Docs == nil {
		return nil, errRetry
	}
	owner, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	var out []receipt
	err = s.Docs.FencedRead(ctx, tenant{uid, ctx.Err}, uid, func(tx *docstore.Tx) error {
		out = nil
		scan := docstore.GroupScan{Collection: "raw_live_routes", Fields: []string{"receipt", "path"}, Limit: 500, Filters: []docstore.Filter{{Field: "published_for", Operator: "==", Value: rid}}}
		for {
			rows, e := tx.ScanChildren(owner, scan)
			if e != nil {
				return e
			}
			for _, row := range rows {
				data, e := json.Marshal(row.Fields["receipt"])
				var r receipt
				if e != nil || json.Unmarshal(data, &r) != nil || r.Path != row.Fields["path"] || !strings.HasSuffix(row.Path, "/"+checksum([]byte(strings.TrimSuffix(r.Path, ".enc")))) || !s.streaming && len(out) >= 10000 {
					return errRetry
				}
				out = append(out, r)
			}
			if len(rows) < scan.Limit {
				return nil
			}
			scan.AfterPath = rows[len(rows)-1].Path
		}
	})
	return out, err
}

func (s Chunks) regionalPack(ctx context.Context, uid, rid string, r receipt, media, manifests *listing) ([]chunk, error) {
	gen, err := strconv.ParseInt(r.Generation, 10, 64)
	if err != nil || gen <= 0 || r.Bucket == "" || r.Bucket != s.Regional || !strings.HasPrefix(r.Path, "raw-live/"+uid+"/"+rid+"/") || r.Version == "" || r.Samples < 0 {
		return nil, errRetry
	}
	o := media.match(ctx, r.Path, r.Generation, r.SHA)
	if o == nil {
		if o, err = s.object(ctx, r.Bucket, r.Path, gen); err != nil {
			return nil, err
		}
	}
	if r.SHA == "" || r.SHA != o.Metadata["sha256"] || strconv.Itoa(r.Rate) != o.Metadata["sample_rate"] {
		return nil, ErrChanged
	}
	if !s.skipPack(o) {
		if listed := manifests.match(ctx, r.Manifest, r.Version, r.Digest); listed != nil {
			entries, e := s.pack(ctx, uid, rid, o, r, listed)
			if e == nil {
				return entries, nil
			}
			// The object may have changed since the listing. Its live metadata decides.
			manifests.count("stale")
		}
	}
	return s.pack(ctx, uid, rid, o, r, nil)
}

func (s Chunks) manifestIndex(ctx context.Context, bucket, uid, rid string) (map[string]*gcs.Object, error) {
	prefix := "audio-outbox/" + uid + "/"
	rows, err := s.list(ctx, bucket, prefix+rid+"/")
	if err != nil {
		return nil, err
	}
	index := make(map[string]*gcs.Object)
	for _, o := range rows {
		if o.Metadata["format"] != "audio-custody-manifest-v1" {
			continue
		}
		dir := directory(o.Name, prefix)
		if _, exists := index[dir]; exists {
			index[dir] = nil
		} else {
			index[dir] = o
		}
	}
	return index, nil
}

func directory(path, prefix string) string {
	name := strings.TrimPrefix(path, prefix)
	dir, _, _ := strings.CutLast(name, "/")
	return dir
}

func (s Chunks) rawInventory(ctx context.Context, bucket, uid, rid string) ([]chunk, error) {
	prefix := "raw-live/" + uid + "/"
	rows, err := s.list(ctx, bucket, prefix+rid+"/")
	if err != nil {
		return nil, err
	}
	packs, err := s.privatePacks(ctx, bucket, uid, rid, rows)
	if err != nil {
		return nil, err
	}
	if s.Regional != "" {
		routes, e := s.routes(ctx, uid, rid)
		if e != nil {
			return nil, e
		}
		if !s.streaming && len(routes)+len(rows) > 10000 {
			return nil, errRetry
		}
		if packs, err = s.regionalPacks(ctx, uid, rid, routes, packs); err != nil {
			return nil, err
		}
	}
	slices.SortStableFunc(packs, byCreated)
	return packs, nil
}

func byCreated(a, b chunk) int {
	x, e := time.Parse(time.RFC3339Nano, a.obj.TimeCreated)
	y, f := time.Parse(time.RFC3339Nano, b.obj.TimeCreated)
	if e != nil && f == nil {
		return 1
	}
	if e == nil && f != nil {
		return -1
	}
	return cmp.Or(x.Compare(y), cmp.Compare(a.stamp, b.stamp))
}

func needsManifest(o *gcs.Object) bool {
	m := o.Metadata
	return m["frame_schema"] == "" && m["gap_count"] != "0"
}

func (s Chunks) skipPack(o *gcs.Object) bool {
	layout, present := o.Metadata["source_layout"]
	return present && layout != "mono" || o.Metadata["clock_source"] == "arrival_estimate" || s.DisableGapped && needsManifest(o)
}

func (s Chunks) privatePacks(ctx context.Context, bucket, uid, rid string, rows []*gcs.Object) ([]chunk, error) {
	prefix := "raw-live/" + uid + "/"
	var index map[string]*gcs.Object
	rows = slices.DeleteFunc(rows, s.skipPack)
	if slices.ContainsFunc(rows, needsManifest) {
		var err error
		index, err = s.manifestIndex(ctx, bucket, uid, rid)
		if err != nil {
			return nil, err
		}
	}
	var packs []chunk
	for _, o := range rows {
		m := o.Metadata
		var manifest *gcs.Object
		if needsManifest(o) {
			manifest = index[directory(o.Name, prefix)]
			if manifest == nil {
				return nil, errRetry
			}
		}
		r := receipt{mediaRef: mediaRef{bucket, o.Name, strconv.FormatInt(o.Generation, 10), m["sha256"]}, Manifest: m["custody_manifest_path"], Samples: -1}
		if manifest != nil {
			r.Manifest = manifest.Name
		}
		entries, e := s.pack(ctx, uid, rid, o, r, manifest)
		if e != nil {
			return nil, e
		}
		packs = append(packs, entries...)
		if !s.streaming && len(packs) > 10000 {
			return nil, errRetry
		}
	}
	return packs, nil
}

func (s Chunks) pack(ctx context.Context, uid, rid string, o *gcs.Object, r receipt, listed *gcs.Object) ([]chunk, error) {
	m := o.Metadata
	if s.skipPack(o) {
		return nil, nil
	}
	start, ok := parsed(m["capture_start"])
	end, valid := parsed(m["capture_end"])
	gaps, e := strconv.Atoi(m["gap_count"])
	rate, err := strconv.Atoi(m["sample_rate"])
	framed := m["frame_schema"] == frameSchema
	if !ok || !valid || end <= start || e != nil || gaps < 0 || err != nil || rate <= 0 || rate > 384000 || o.Generation <= 0 || m["channels"] != "1" || !framed && m["frame_schema"] != "" {
		return nil, errRetry
	}
	switch m["codec"] {
	case "pcm16", "pcm8", "opus", "flac":
	case "aac":
		if !s.AAC || m["format"] != "aac-adts" {
			return nil, nil
		}
	default:
		return nil, nil
	}
	c := chunk{streaming: s.streaming, obj: o, bucket: r.Bucket, raw: true, stamp: start, legacy: start, until: end}
	if !framed && gaps == 0 && r.Version == "" {
		c.count = rawSamples(o)
		if c.count <= 0 || !s.streaming && end-start > float64(pb.Limit)/32000 {
			return nil, errRetry
		}
		c.expected = c.count
		return []chunk{c}, nil
	}
	if r.Manifest == "" {
		return nil, errRetry
	}
	r.Rate = rate
	frames, err := s.table(ctx, uid, rid, r, listed, framed)
	if err != nil {
		return nil, err
	}
	// A pause cuts the unframed PCM pack. Its first checkpoint still
	// marks that pause, but the media counts only gaps inside this pack.
	// Include the leading marker without excusing any internal mismatch.
	if !framed && r.Version != "" && gaps == 0 && frames[0].Gap != nil && *frames[0].Gap {
		gaps++
	}
	return frameEntries(c, frames, rate, framed, gaps, r.Samples)
}
