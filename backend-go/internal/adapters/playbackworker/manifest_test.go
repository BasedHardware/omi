package playbackworker

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"errors"
	"os"
	"testing"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// manifestFixture is written by the Python writer; test_audio_manifest_gzip.py reads the same file.
type manifestFixture struct {
	Secret string `json:"secret"`
	PCM    []byte `json:"pcm"`
	Cases  map[string]struct {
		Receipt receipt `json:"receipt"`
		Objects []struct {
			Name       string            `json:"name"`
			Generation int64             `json:"generation"`
			Metadata   map[string]string `json:"metadata"`
			Data       []byte            `json:"data"`
		} `json:"objects"`
	} `json:"cases"`
	Oversize []byte `json:"oversize_gzip"`
}

func manifests(t *testing.T) manifestFixture {
	t.Helper()
	data, err := os.ReadFile("testdata/manifests.json")
	if err != nil {
		t.Fatal(err)
	}
	var f manifestFixture
	if err = json.Unmarshal(data, &f); err != nil {
		t.Fatal(err)
	}
	return f
}

func TestManifestForms(t *testing.T) {
	f := manifests(t)
	if len(f.Cases) != 4 {
		t.Fatalf("want plain and gzip, each standard and enhanced; got %d cases", len(f.Cases))
	}
	codec := crypt.New(f.Secret)
	for name, c := range f.Cases {
		t.Run(name, func(t *testing.T) {
			var rows []archiveObject
			for _, o := range c.Objects {
				rows = append(rows, archiveObject{&gcs.Object{Bucket: c.Receipt.Bucket, Name: o.Name, Generation: o.Generation, Size: uint64(len(o.Data)), Metadata: o.Metadata}, o.Data})
			}
			s := archive(t, rows...)
			s.Codec, s.Buckets = &codec, func(string) []string { return []string{c.Receipt.Bucket} }
			parts, err := s.inventory(t.Context(), "owner", "record")
			if err != nil || len(parts) != 2 || parts[0].stamp != 1000 || parts[1].stamp != 1001 {
				t.Fatal(parts, err)
			}
			var pcm []byte
			for _, part := range parts {
				whole, e := s.read(t.Context(), "owner", part)
				if e != nil {
					t.Fatal(e)
				}
				piece, e := fragment(whole, part)
				if e != nil {
					t.Fatal(e)
				}
				pcm = append(pcm, piece...)
			}
			if !bytes.Equal(pcm, f.PCM) {
				t.Fatal("decoded PCM differs from the captured PCM")
			}
		})
	}
}

func TestManifestDecompressionRefusals(t *testing.T) {
	f := manifests(t)
	named := map[string]string{"manifest_encoding": "gzip"}
	pack := func(plain []byte) []byte {
		var out bytes.Buffer
		w := gzip.NewWriter(&out)
		if _, err := w.Write(plain); err != nil {
			t.Fatal(err)
		}
		if err := w.Close(); err != nil {
			t.Fatal(err)
		}
		return out.Bytes()
	}
	exact := make([]byte, maxManifest)
	if got, err := plainManifest(pack(exact), named); err != nil || !bytes.Equal(got, exact) {
		t.Fatalf("refused a manifest at the bound: %v", err)
	}
	small := pack([]byte("{}"))
	for name, data := range map[string][]byte{
		"oversize": f.Oversize, "empty": nil, "truncated": small[:len(small)-1],
		"trailing": append(bytes.Clone(small), 'x'), "two members": append(bytes.Clone(small), small...), "plain": []byte("{}"),
	} {
		if _, err := plainManifest(data, named); !errors.Is(err, pb.ErrInvalid) {
			t.Errorf("%s: got %v", name, err)
		}
	}
	if _, err := plainManifest(small, map[string]string{"manifest_encoding": "zstd"}); !errors.Is(err, pb.ErrInvalid) {
		t.Errorf("unknown encoding: got %v", err)
	}
}
