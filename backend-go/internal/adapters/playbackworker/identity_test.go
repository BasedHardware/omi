package playbackworker

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"slices"
	"testing"

	gcs "google.golang.org/api/storage/v1"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func fixture(t *testing.T) (snapshot, doc) {
	t.Helper()
	data, err := os.ReadFile("testdata/python.json")
	if err != nil {
		t.Fatal(err)
	}
	var d doc
	if err = json.Unmarshal(data, &d); err != nil {
		t.Fatal(err)
	}
	owner, ok := d["owner"].(doc)
	if !ok {
		t.Fatal("owner")
	}
	rec, ok := d["recording"].(doc)
	if !ok {
		t.Fatal("recording")
	}
	return snapshot{owner: owner, recordings: map[string]doc{"r": rec}}, d
}

func TestPythonFingerprints(t *testing.T) {
	s, want := fixture(t)
	rec := s.recordings["r"]
	files, err := pb.Rows(rec["audio_files"])
	if err != nil {
		t.Fatal(err)
	}
	if got, e := fingerprint(files, s.owner["started_at"]); e != nil || got != want["artifact"] {
		t.Fatal(got, e)
	}
	if got, e := eagerFingerprint(files); e != nil || got != want["eager"] {
		t.Fatal(got, e)
	}
	claims := rec["claims"]
	for _, key := range []string{"fingerprint", "absent", "pending"} {
		switch key {
		case "absent":
			rec["claims"] = []any{}
		case "pending":
			rec["claims"] = claims
			delete(files[0], "chunk_timestamps")
		}
		p, e := pb.Snapshot("c", s.owner, s.recordings, s.ordinary)
		if e != nil {
			t.Fatal(e)
		}
		if got, x := digest(p.Material); x != nil || got != want[key] {
			t.Fatal(key, got, x)
		}
		if got, x := digest(p.Scope); x != nil || got != want["scope"] {
			t.Fatal(got, x)
		}
		if key == "fingerprint" {
			var out pb.Timeline
			pcm := bytes.Repeat([]byte{1}, 64000)
			clear(pcm[16000:32000])
			if e = out.Append(p.Parts[0], pcm); e != nil || bytes.Contains(out.PCM, []byte{0}) || len(out.PCM) != 32000 {
				t.Fatal(e, len(out.PCM))
			}
			spans := []pb.Span{{File: "f", Wall: 3.25, Length: 0.25}, {File: "f", Wall: 4, Offset: 0.25, Length: 0.75}}
			if !slices.Equal(out.Spans, spans) {
				t.Fatal(out.Spans)
			}
		} else if len(p.Parts) != 0 || p.Pending != (key == "pending") {
			t.Fatal(p)
		}
	}
}

func TestPinnedSources(t *testing.T) {
	_, want := fixture(t)
	o := &gcs.Object{Name: "chunks/u/r/101.0.bin", Generation: 42, Size: 64000}
	c, ok := projection("primary", "chunks/u/r/", o)
	if !ok {
		t.Fatal("projection")
	}
	f := doc{"source_fingerprint": want["source"], "chunk_timestamps": []any{101.0}}
	if _, e := selectParts([]chunk{c}, f, "primary"); e != nil {
		t.Fatal(e)
	}
	o.Generation++
	if _, e := selectParts([]chunk{c}, f, "primary"); !errors.Is(e, ErrChanged) {
		t.Fatal(e)
	}
}

func TestRawFragment(t *testing.T) {
	o := &gcs.Object{Name: "raw-live/u/r/a.bin", Generation: 2, Metadata: map[string]string{"capture_start": "10", "capture_end": "14", "gap_count": "0", "channels": "1", "codec": "pcm16", "sample_rate": "16000"}}
	encoded := chunk{stamp: 11, span: doc{"start": 11.0, "samples": int64(16000), "sample_rate": int64(16000)}}
	parts, e := (Chunks{}).uncovered([]chunk{{obj: o, bucket: "b", raw: true, stamp: 10, legacy: 10, until: 14, count: 64000}}, []chunk{encoded})
	if e != nil || len(parts) != 3 || parts[1].count != 16000 || parts[2].offset != 32000 || parts[2].count != 32000 {
		t.Fatal(parts, e)
	}
	o.Metadata["gap_count"] = "1"
	if _, e = (Chunks{}).pack(t.Context(), "u", "r", o, receipt{Samples: -1}, nil); !errors.Is(e, errRetry) {
		t.Fatal(e)
	}
}
