package playbackworker

import (
	"bytes"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

type archiveObject struct {
	object *gcs.Object
	data   []byte
}

func archive(t *testing.T, rows ...archiveObject) Chunks {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, path, _ := strings.Cut(r.URL.Path, "/b/")
		bucket, key, _ := strings.Cut(path, "/o")
		key = strings.TrimPrefix(key, "/")
		q := r.URL.Query()
		if r.Method != http.MethodGet {
			t.Error("unexpected write")
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		var list gcs.Objects
		for _, row := range rows {
			o := row.object
			if bucket != o.Bucket {
				continue
			}
			if key == "" && strings.HasPrefix(o.Name, q.Get("prefix")) {
				if bucket == "regional" {
					t.Error("regional discovery via LIST")
				}
				list.Items = append(list.Items, o)
				continue
			}
			if key != o.Name {
				continue
			}
			pre := q.Get("ifGenerationMatch")
			if pre != "" && pre != strconv.FormatInt(o.Generation, 10) {
				w.WriteHeader(http.StatusPreconditionFailed)
				return
			}
			if q.Get("alt") == "media" {
				if pre == "" {
					t.Error("unpinned download")
				}
				if _, e := w.Write(row.data); e != nil {
					t.Error(e)
				}
			} else if e := json.NewEncoder(w).Encode(o); e != nil {
				t.Error(e)
			}
			return
		}
		if key != "" {
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if e := json.NewEncoder(w).Encode(list); e != nil {
			t.Error(e)
		}
	}))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	return Chunks{Objects: client.Objects, Buckets: func(string) []string { return []string{"private"} }, RawEnabled: func(string) bool { return true }}
}

func packFixture(t *testing.T, bucketName string, framed bool) (archiveObject, archiveObject, receipt) {
	t.Helper()
	data := append(bytes.Repeat([]byte{1, 0}, 160), bytes.Repeat([]byte{2, 0}, 160)...)
	const media = "raw-live/u/r/part/a.bin"
	const manifest = "audio-outbox/u/r/part/m.bin"
	meta := map[string]string{"codec": "pcm16", "format": "pcm16le", "channels": "1", "sample_rate": "16000", "capture_start": "10", "capture_end": "11.01", "gap_count": "1", "sha256": checksum(data)}
	if framed {
		meta["frame_schema"] = frameSchema
		meta["custody_manifest_path"] = manifest
	}
	raw := archiveObject{&gcs.Object{Bucket: bucketName, Name: media, Generation: 5, Size: uint64(len(data)), Metadata: meta}, data}
	ref := mediaRef{bucketName, media, "5", checksum(data)}
	frames := []doc{{"start": 10.0, "samples": 160, "gap_before": false, "sequence": 1}, {"start": 11.0, "samples": 160, "gap_before": true, "sequence": 2}}
	body, err := json.Marshal(doc{"schema": "audio_custody_v1", "media": ref, "capture": meta, "frames": frames})
	if err != nil {
		t.Fatal(err)
	}
	m := archiveObject{&gcs.Object{Bucket: bucketName, Name: manifest, Generation: 7, Size: uint64(len(body)), Metadata: map[string]string{"format": "audio-custody-manifest-v1", "sha256": checksum(body)}}, body}
	return raw, m, receipt{mediaRef: ref, Manifest: manifest, Version: "7", Digest: checksum(body), PCM: checksum(data), Rate: 16000, Samples: 320}
}

func assertGap(t *testing.T, s Chunks, raw archiveObject) {
	t.Helper()
	file := doc{"chunk_timestamps": []any{10.0, 11.0}}
	p := pb.Part{Recording: "r", File: file}
	pcm, err := s.PCM(t.Context(), "u", p)
	want := append(bytes.Clone(raw.data[:320]), make([]byte, 31680)...)
	want = append(want, raw.data[320:]...)
	if err != nil || !bytes.Equal(pcm, want) {
		t.Fatalf("gap: got %d bytes want %d: %v", len(pcm), len(want), err)
	}
}

func TestCustodyGap(t *testing.T) {
	for _, framed := range []bool{false, true} {
		raw, m, _ := packFixture(t, "private", framed)
		s := archive(t, raw, m)
		assertGap(t, s, raw)
		parts, err := s.inventory(t.Context(), "u", "r")
		if err != nil || len(parts) != 2 || parts[1].offset != 160 || parts[1].identity("private")["raw_source_start"] != nil {
			t.Fatal(parts, err)
		}
		m.object.Metadata["sha256"] = "changed"
		if _, err = s.inventory(t.Context(), "u", "r"); !errors.Is(err, ErrChanged) {
			t.Fatal(err)
		}
	}
}

func TestFramedProjection(t *testing.T) {
	raw, m, r := packFixture(t, "private", true)
	body, err := json.Marshal(r)
	if err != nil {
		t.Fatal(err)
	}
	raw.object.Name = "chunks/u/r/10.000-11.000.batch.bin"
	raw.object.Metadata = map[string]string{"record_sample_rate": "16000", "framed_receipt": string(body), "pcm_sha256": r.PCM}
	s := archive(t, raw, m)
	assertGap(t, s, raw)
}

func TestRegionalReceipt(t *testing.T) {
	raw, m, r := packFixture(t, "regional", true)
	s := archive(t, raw, m)
	s.Regional = "regional"
	parts, err := s.regionalPack(t.Context(), "u", "r", r, nil, nil)
	if err != nil || len(parts) != 2 || parts[0].identity("private")["bucket"] != "regional" {
		t.Fatal(parts, err)
	}
	if _, err = s.regionalPack(t.Context(), "other", "r", r, nil, nil); err == nil {
		t.Fatal("accepted foreign path")
	}
	for _, change := range []func(*receipt){
		func(x *receipt) { x.Version = "6" }, func(x *receipt) { x.Generation = "4" }, func(x *receipt) { x.Digest = "bad" }, func(x *receipt) { x.Samples++ }, func(x *receipt) { x.Bucket = "private" },
	} {
		bad := r
		change(&bad)
		if _, err = s.regionalPack(t.Context(), "u", "r", bad, nil, nil); err == nil {
			t.Fatal("accepted stale receipt")
		}
	}
}

func TestRegionalDiscovery(t *testing.T) {
	bench := docstoretest.Open(t)
	raw, m, r := packFixture(t, "regional", false)
	s := archive(t, raw, m)
	s.Regional, s.Docs = "regional", bench.Store
	body, err := json.Marshal(r)
	if err != nil {
		t.Fatal(err)
	}
	var fields doc
	if err = json.Unmarshal(body, &fields); err != nil {
		t.Fatal(err)
	}
	ref := bench.Raw.Doc("users/u/raw_live_routes/" + checksum([]byte(r.Path)))
	row := doc{"path": r.Path, "bucket": r.Bucket, "receipt": fields}
	if _, err = ref.Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
	if parts, e := s.inventory(t.Context(), "u", "r"); e != nil || len(parts) != 0 {
		t.Fatal("reservation became visible", e)
	}
	row["published_for"] = "r"
	if _, err = ref.Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
	assertGap(t, s, raw)
}

func TestManifestAmbiguity(t *testing.T) {
	raw, m, _ := packFixture(t, "private", false)
	other := *m.object
	other.Name = "audio-outbox/u/r/part/other.bin"
	for _, s := range []Chunks{archive(t, raw), archive(t, raw, m, archiveObject{&other, m.data})} {
		if _, err := s.inventory(t.Context(), "u", "r"); !errors.Is(err, errRetry) {
			t.Fatal(err)
		}
	}
}

func TestMultiChannelPackDoesNotBlockProjection(t *testing.T) {
	data := bytes.Repeat([]byte{3, 0}, 160)
	projection := archiveObject{&gcs.Object{Bucket: "private", Name: "chunks/u/r/10.bin", Generation: 9, Size: uint64(len(data))}, data}
	part := pb.Part{Recording: "r", File: doc{"chunk_timestamps": []any{10.0}}}
	for _, framed := range []bool{false, true} {
		raw, _, _ := packFixture(t, "private", framed)
		raw.object.Metadata["source_layout"] = "multi-channel"
		// Neither gapped nor framed packs with this layout need a manifest.
		s := archive(t, raw, projection)
		got, err := s.PCM(t.Context(), "u", part)
		if err != nil || !bytes.Equal(got, data) {
			t.Errorf("framed=%t: got %d bytes from projection: %v", framed, len(got), err)
		}
	}
}

// A merge stores raw audio that files already cover under set-aside, never beside the packs this reader lists.
func TestSetAsidePackDoesNotBlockProjection(t *testing.T) {
	data := bytes.Repeat([]byte{3, 0}, 160)
	projection := archiveObject{&gcs.Object{Bucket: "private", Name: "chunks/u/r/10.bin", Generation: 9, Size: uint64(len(data))}, data}
	part := pb.Part{Recording: "r", File: doc{"chunk_timestamps": []any{10.0}}}
	first, m, _ := packFixture(t, "private", false)
	twin := *m.object
	twin.Name = "audio-outbox/u/r/part/other.bin"
	noRate, _, _ := packFixture(t, "private", false)
	noRate.object.Metadata["gap_count"] = "0"
	delete(noRate.object.Metadata, "sample_rate")
	for name, rows := range map[string][]archiveObject{"two manifests": {first, m, {&twin, m.data}}, "no rate": {noRate}} {
		if _, err := archive(t, append(rows, projection)...).PCM(t.Context(), "u", part); !errors.Is(err, errRetry) {
			t.Errorf("%s: beside the listed packs: %v", name, err)
		}
		for _, row := range rows {
			kind, rest, _ := strings.Cut(row.object.Name, "/u/r/")
			row.object.Name = "audio-outbox/u/r/set-aside/" + kind + "/source/" + rest
		}
		got, err := archive(t, append(rows, projection)...).PCM(t.Context(), "u", part)
		if err != nil || !bytes.Equal(got, data) {
			t.Errorf("%s: got %d bytes from projection: %v", name, len(got), err)
		}
	}
}

func TestRegionalMultiChannelPackSkipped(t *testing.T) {
	raw, _, r := packFixture(t, "regional", true)
	raw.object.Metadata["source_layout"] = "multi-channel"
	s := archive(t, raw)
	s.Regional = "regional"
	if parts, err := s.regionalPack(t.Context(), "u", "r", r, nil, nil); err != nil || len(parts) != 0 {
		t.Fatal(parts, err)
	}
}

func TestRegionalReceiptAfterPause(t *testing.T) {
	raw, m, r := packFixture(t, "regional", false)
	// The discontinuity cut the previous window. The new PCM pack has no
	// internal gap but its first frame still marks the preceding pause.
	raw.object.Metadata["gap_count"] = "0"
	raw.object.Metadata["capture_end"] = "10.02"
	body, err := json.Marshal(doc{
		"schema": "audio_custody_v1", "media": r.mediaRef, "capture": raw.object.Metadata,
		"frames": []doc{{"start": 10.0, "samples": 320, "gap_before": true, "sequence": 2}},
	})
	if err != nil {
		t.Fatal(err)
	}
	m.data, m.object.Size, r.Digest = body, uint64(len(body)), checksum(body)
	m.object.Metadata["sha256"] = r.Digest
	s := archive(t, raw, m)
	s.Regional = "regional"
	parts, err := s.regionalPack(t.Context(), "u", "r", r, nil, nil)
	if err != nil || len(parts) != 1 || parts[0].count != 320 {
		t.Fatalf("regional window after pause: %d parts, %v", len(parts), err)
	}
}
