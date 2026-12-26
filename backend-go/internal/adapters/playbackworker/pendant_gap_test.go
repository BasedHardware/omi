//go:build cgo && libopus

package playbackworker

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"os"
	"strconv"
	"testing"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec/opusdectest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// test_pendant_journal_playback.py verifies the exact writer bytes, in commit order A, C, B.
type pendantPack struct {
	Receipt  doc               `json:"receipt"`
	Created  string            `json:"created"`
	Metadata map[string]string `json:"metadata"`
	Media    []byte            `json:"media"`
	Manifest []byte            `json:"manifest"`
}

func pendantPacks(t *testing.T) []pendantPack {
	t.Helper()
	data, err := os.ReadFile("testdata/pendant_gap.json.gz")
	if err != nil {
		t.Fatal(err)
	}
	reader, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	var packs []pendantPack
	if err = json.NewDecoder(reader).Decode(&packs); err != nil {
		t.Fatal(err)
	}
	if err = reader.Close(); err != nil {
		t.Fatal(err)
	}
	if len(packs) != 3 || packs[2].Metadata["frame_schema"] != frameSchema {
		t.Fatal("missing framed gap")
	}
	return packs
}

func TestPendantGapRegionalPlayback(t *testing.T) {
	bench := docstoretest.Open(t)
	packs := pendantPacks(t)
	var objects []archiveObject
	for _, p := range packs {
		object := func(prefix string, body []byte, meta map[string]string) archiveObject {
			generation, err := strconv.ParseInt(pb.Text(p.Receipt[prefix+"generation"]), 10, 64)
			if err != nil {
				t.Fatal(err)
			}
			return archiveObject{&gcs.Object{
				Bucket: pb.Text(p.Receipt["bucket"]), Name: pb.Text(p.Receipt[prefix+"path"]),
				Generation: generation, Size: uint64(len(body)), TimeCreated: p.Created, Metadata: meta,
			}, body}
		}
		media := object("", p.Media, p.Metadata)
		manifest := object("manifest_", p.Manifest, map[string]string{"sha256": checksum(p.Manifest), "format": "audio-custody-manifest-v1"})
		objects = append(objects, media, manifest)
		ref := bench.Raw.Doc("users/owner/raw_live_routes/" + checksum([]byte(media.object.Name)))
		row := doc{"path": media.object.Name, "bucket": media.object.Bucket, "published_for": "cid", "conversation_id": "cid", "receipt": p.Receipt}
		if _, err := ref.Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	s := archive(t, objects...)
	s.Regional, s.Docs = objects[0].object.Bucket, bench.Store
	s.Opus = func(rate int) (Decoder, error) { return opusdectest.New(t, rate), nil }
	file := doc{"chunk_timestamps": []any{1000.0, 1000.5, 1001.0}}
	got, err := s.PCM(t.Context(), "owner", pb.Part{Recording: "cid", File: file})
	if err != nil {
		t.Fatal(err)
	}

	// Decode the complete WALs independently of inventory, manifest slicing and the timeline.
	// The earlier C owns the 8,000 samples it shares with the tail of B.
	var want []byte
	for _, i := range []int{0, 2, 1} {
		pcm, err := s.wal(packs[i].Media, nil, 16000)
		if err != nil || len(pcm) != []int{16000, 32000, 32000}[i] {
			t.Fatalf("pack %d: %d bytes, %v", i, len(pcm), err)
		}
		if i == 2 {
			pcm = pcm[:16000]
		}
		want = append(want, pcm...)
	}
	if !bytes.Equal(got, want) {
		t.Fatalf("expected A, first half of B, C (%d bytes), got %d bytes", len(want), len(got))
	}
}
