package opusdec_test

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

// The fixtures are written by testdata/generate.py from Python's own decode path.

type fixtureFrame struct {
	In    []byte `json:"in"`
	Out   []byte `json:"out"`
	Error int    `json:"error"`
}

type fixtureCase struct {
	Name         string         `json:"name"`
	Note         string         `json:"note"`
	Codec        string         `json:"codec"`
	DecoderCodec string         `json:"decoder_codec"`
	SampleRate   int            `json:"sample_rate"`
	Capacity     int            `json:"capacity"`
	Frames       []fixtureFrame `json:"frames"`
}

type fixtureCodecFrame struct {
	Codec              string `json:"codec"`
	DecoderCodec       string `json:"decoder_codec"`
	LC3ChunkSize       int    `json:"lc3_chunk_size"`
	LC3FrameDurationUS int    `json:"lc3_frame_duration_us"`
}

type fixtureCapacity struct {
	SampleRate int `json:"sample_rate"`
	Samples    int `json:"samples"`
}

type fixtureManifest struct {
	Libopus     string              `json:"libopus"`
	Machine     string              `json:"machine"`
	Cases       []string            `json:"cases"`
	CodecFrames []fixtureCodecFrame `json:"codec_frames"`
	Capacity    []fixtureCapacity   `json:"capacity"`
}

func readJSON(tb testing.TB, name string, into any) {
	tb.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		tb.Fatal(err)
	}
	if err := json.Unmarshal(data, into); err != nil {
		tb.Fatalf("%s: %v", name, err)
	}
}

func loadManifest(tb testing.TB) fixtureManifest {
	tb.Helper()
	var m fixtureManifest
	readJSON(tb, "manifest.json", &m)
	if len(m.Cases) == 0 || len(m.CodecFrames) == 0 || len(m.Capacity) == 0 {
		tb.Fatal("manifest.json is empty: regenerate it with testdata/generate.py")
	}
	return m
}

func loadCases(tb testing.TB, m fixtureManifest) []fixtureCase {
	tb.Helper()
	cases := make([]fixtureCase, 0, len(m.Cases))
	for _, name := range m.Cases {
		cases = append(cases, loadCase(tb, name))
	}
	return cases
}

func loadCase(tb testing.TB, name string) fixtureCase {
	tb.Helper()
	var c fixtureCase
	readJSON(tb, name+".json", &c)
	if c.Name != name || len(c.Frames) == 0 {
		tb.Fatalf("%s.json: name %q with %d frames", name, c.Name, len(c.Frames))
	}
	return c
}

// opusCases are the fixtures decoded by libopus.
func opusCases(tb testing.TB) (fixtureManifest, []fixtureCase) {
	tb.Helper()
	m := loadManifest(tb)
	var out []fixtureCase
	for _, c := range loadCases(tb, m) {
		if c.DecoderCodec == "opus" {
			out = append(out, c)
		}
	}
	if len(out) == 0 {
		tb.Fatal("no opus fixtures")
	}
	return m, out
}
