package silero_test

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/silero"
)

// modelEnv names the model file when the repository's backend/ tree is not next to this
// one, as in the image's test stage.
const modelEnv = "SILERO_VAD_MODEL"

// fixtureManifest is testdata/manifest.json, written by testdata/generate.py.
type fixtureManifest struct {
	ModelPath      string        `json:"model_path"`
	ModelSHA256    string        `json:"model_sha256"`
	Onnxruntime    string        `json:"onnxruntime"`
	Machine        string        `json:"machine"`
	System         string        `json:"system"`
	SampleRate     int           `json:"sample_rate"`
	WindowSamples  int           `json:"window_samples"`
	ContextSamples int           `json:"context_samples"`
	StateShape     []int         `json:"state_shape"`
	Threshold      float64       `json:"threshold"`
	Normalize      normalization `json:"normalize"`
	Cases          []fixture     `json:"cases"`
	NearestMargin  float64       `json:"nearest_threshold_margin"`
}

type normalization struct {
	Int16       []int16  `json:"int16"`
	Float32Bits []uint32 `json:"float32_bits"`
}

// fixture is one continuous stream from a fresh state, fed to SpeechClock.accept in Chunks.
type fixture struct {
	Name            string    `json:"name"`
	Source          string    `json:"source"`
	PCMFile         string    `json:"pcm_file"`
	PCMSHA256       string    `json:"pcm_sha256"`
	Chunks          []int     `json:"chunks"`
	WindowsPerChunk []int     `json:"windows_per_chunk"`
	WindowsSHA256   string    `json:"windows_sha256"`
	Probs           []float64 `json:"probs"`
	SpeechWindows   int       `json:"speech_windows"`
	NearThreshold   int       `json:"near_threshold_windows"`
	pcm             []byte
}

func loadManifest(tb testing.TB) fixtureManifest {
	tb.Helper()
	raw, err := os.ReadFile(filepath.Join("testdata", "manifest.json"))
	if err != nil {
		tb.Fatal(err)
	}
	var m fixtureManifest
	if jsonErr := json.Unmarshal(raw, &m); jsonErr != nil {
		tb.Fatal(jsonErr)
	}
	if len(m.Cases) == 0 {
		tb.Fatal("manifest has no cases")
	}
	for i := range m.Cases {
		c := &m.Cases[i]
		c.pcm, err = os.ReadFile(filepath.Join("testdata", c.PCMFile))
		if err != nil {
			tb.Fatal(err)
		}
		if got := sha256Hex(c.pcm); got != c.PCMSHA256 {
			tb.Fatalf("%s: pcm sha256 %s, manifest says %s", c.PCMFile, got, c.PCMSHA256)
		}
		if len(c.Chunks) != len(c.WindowsPerChunk) {
			tb.Fatalf("%s: %d chunks but %d window counts", c.Name, len(c.Chunks), len(c.WindowsPerChunk))
		}
	}
	return m
}

func sha256Hex(b []byte) string {
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

// modelPath is the model Python loads: $SILERO_VAD_MODEL, or the repository's own copy.
func modelPath(tb testing.TB, m fixtureManifest) string {
	tb.Helper()
	if p := os.Getenv(modelEnv); p != "" {
		return p
	}
	return filepath.Join("..", "..", "..", "..", filepath.FromSlash(m.ModelPath))
}

// frameCase feeds a fixture through a fresh framer in the chunks SpeechClock received, and
// returns every window with the count and first sample each chunk produced.
func frameCase(c fixture) (windows []float32, perChunk []int, firsts []uint64) {
	var f silero.WindowFramer
	var buf []float32
	offset := 0
	for _, size := range c.Chunks {
		w := f.Append(buf, c.pcm[offset:offset+size])
		windows = append(windows, w.Samples...)
		perChunk = append(perChunk, w.Count())
		firsts = append(firsts, w.FirstSample)
		buf = w.Samples
		offset += size
	}
	return windows, perChunk, firsts
}

// windowBytes is the float32 little-endian encoding generate.py hashes.
func windowBytes(samples []float32) []byte {
	out := make([]byte, 0, 4*len(samples))
	for _, s := range samples {
		out = appendFloat32LE(out, s)
	}
	return out
}
