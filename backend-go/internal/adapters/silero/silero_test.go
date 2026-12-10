package silero_test

import (
	"encoding/binary"
	"errors"
	"math"
	"math/rand/v2"
	"os"
	"path/filepath"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/silero"
)

func appendFloat32LE(b []byte, f float32) []byte {
	return binary.LittleEndian.AppendUint32(b, math.Float32bits(f))
}

func TestModelChecksumPinsThePythonModel(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	if m.ModelSHA256 != silero.ModelSHA256 {
		t.Fatalf("fixtures were generated with model %s; the pin is %s", m.ModelSHA256, silero.ModelSHA256)
	}
	if err := silero.VerifyModelChecksum(modelPath(t, m)); err != nil {
		t.Fatalf("%s does not match the pin: %v", modelPath(t, m), err)
	}
}

func TestAnyOtherModelIsRefused(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	model, err := silero.ReadModel(modelPath(t, m))
	if err != nil {
		t.Fatal(err)
	}
	altered := slices.Clone(model)
	altered[len(altered)/2] ^= 1
	var mismatch *silero.ChecksumError
	for name, b := range map[string][]byte{"one bit flipped": altered, "empty": nil, "truncated": model[:1000]} {
		if err := silero.VerifyModelBytes(b); !errors.As(err, &mismatch) {
			t.Fatalf("%s: got %v, want *ChecksumError", name, err)
		}
	}
	path := filepath.Join(t.TempDir(), "silero_vad.onnx")
	if err := os.WriteFile(path, altered, 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := silero.ReadModel(path); !errors.As(err, &mismatch) {
		t.Fatalf("altered file: got %v, want *ChecksumError", err)
	}
	if err := silero.VerifyModelChecksum(filepath.Join(t.TempDir(), "missing.onnx")); err == nil || errors.As(err, &mismatch) {
		t.Fatalf("missing file: got %v, want an open error", err)
	}
}

func TestReadModelRefusesAFileLargerThanAnyModel(t *testing.T) {
	t.Parallel()
	path := filepath.Join(t.TempDir(), "huge.onnx")
	f, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := f.Truncate(64 << 20); err != nil {
		t.Fatal(err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
	if _, err := silero.ReadModel(path); !errors.Is(err, silero.ErrModelTooLarge) {
		t.Fatalf("got %v, want ErrModelTooLarge", err)
	}
}

func TestConstantsMatchPython(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	state := 1
	for _, d := range m.StateShape {
		state *= d
	}
	got := []float64{silero.SampleRate, silero.WindowSamples, silero.ContextSamples, silero.StateLen, silero.Threshold}
	want := []float64{float64(m.SampleRate), float64(m.WindowSamples), float64(m.ContextSamples), float64(state), m.Threshold}
	if !slices.Equal(got, want) {
		t.Fatalf("rate, window, context, state, threshold = %v; Python has %v", got, want)
	}
}

func TestNormalizationMatchesNumpyBitForBit(t *testing.T) {
	t.Parallel()
	n := loadManifest(t).Normalize
	pcm := make([]byte, 2*silero.WindowSamples)
	for i, v := range n.Int16 {
		binary.LittleEndian.PutUint16(pcm[2*i:], uint16(v))
	}
	var f silero.WindowFramer
	w := f.Append(nil, pcm)
	if w.Count() != 1 {
		t.Fatalf("got %d windows from one window of PCM", w.Count())
	}
	for i, v := range n.Int16 {
		if got := math.Float32bits(w.Samples[i]); got != n.Float32Bits[i] {
			t.Fatalf("int16 %d: float32 bits %#08x, numpy %#08x", v, got, n.Float32Bits[i])
		}
	}
}

func TestFramerMatchesSpeechClockWindowForWindow(t *testing.T) {
	t.Parallel()
	for _, c := range loadManifest(t).Cases {
		windows, perChunk, firsts := frameCase(c)
		if !slices.Equal(perChunk, c.WindowsPerChunk) {
			t.Fatalf("%s: windows per chunk differ from SpeechClock's", c.Name)
		}
		if got := sha256Hex(windowBytes(windows)); got != c.WindowsSHA256 {
			t.Fatalf("%s: window samples hash %s, SpeechClock scored %s", c.Name, got, c.WindowsSHA256)
		}
		if got := len(windows) / silero.WindowSamples; got != len(c.Probs) {
			t.Fatalf("%s: %d windows, Python scored %d", c.Name, got, len(c.Probs))
		}
		scored := uint64(0)
		for i, first := range firsts {
			if first != scored {
				t.Fatalf("%s chunk %d: first window sample %d, want %d", c.Name, i, first, scored)
			}
			scored += uint64(perChunk[i]) * silero.WindowSamples
		}
	}
}

func TestFramerOutputDoesNotDependOnChunking(t *testing.T) {
	t.Parallel()
	pcm := loadManifest(t).Cases[0].pcm
	var whole silero.WindowFramer
	want := whole.Append(nil, pcm).Samples
	rng := rand.New(rand.NewPCG(7, 11))
	for trial := range 20 {
		var f silero.WindowFramer
		var got []float32
		for rest := pcm; len(rest) > 0; {
			n := min(len(rest), rng.IntN(1500)+1)
			if trial == 0 {
				n = 1 // byte at a time: every sample is split across two calls
			}
			got = append(got, f.Append(nil, rest[:n]).Samples...)
			rest = rest[n:]
		}
		if !slices.Equal(got, want) {
			t.Fatalf("trial %d: windows differ from framing the stream in one call", trial)
		}
		if f.SamplesSeen() != uint64(len(pcm)/2) || f.PendingSamples() != (len(pcm)/2)%silero.WindowSamples {
			t.Fatalf("trial %d: seen %d pending %d", trial, f.SamplesSeen(), f.PendingSamples())
		}
	}
}

func TestFramerReusesTheCallersBuffer(t *testing.T) {
	pcm := make([]byte, 2*silero.WindowSamples*4+300)
	var f silero.WindowFramer
	buf := f.Append(nil, pcm).Samples
	allocs := testing.AllocsPerRun(100, func() { buf = f.Append(buf, pcm).Samples })
	if allocs != 0 {
		t.Fatalf("%v allocations per call with a buffer already large enough", allocs)
	}
}

func TestAStreamScoresOnlyWholeWindows(t *testing.T) {
	t.Parallel()
	s := (*silero.Model)(nil).NewStream()
	if _, err := s.Prob(make([]float32, silero.WindowSamples-1)); !errors.Is(err, silero.ErrWindowSize) {
		t.Fatalf("short window: got %v, want ErrWindowSize", err)
	}
	got, err := s.AppendProbs(nil, make([]float32, silero.WindowSamples+1))
	if !errors.Is(err, silero.ErrWindowSize) || len(got) != 0 {
		t.Fatalf("partial batch: got %v %v, want ErrWindowSize and no probabilities", got, err)
	}
}

func TestSpeechIsStrictlyAboveTheThreshold(t *testing.T) {
	t.Parallel()
	for p, want := range map[float32]bool{0: false, 0.5: false, math.Nextafter32(0.5, 1): true, 1: true} {
		if silero.Speech(p) != want {
			t.Fatalf("Speech(%v) = %v", p, !want)
		}
	}
}

func BenchmarkFramer(b *testing.B) {
	pcm := make([]byte, 2*silero.WindowSamples*16)
	var f silero.WindowFramer
	var buf []float32
	b.SetBytes(int64(len(pcm)))
	b.ReportAllocs()
	for b.Loop() {
		buf = f.Append(buf, pcm).Samples
	}
	b.ReportMetric(float64(b.Elapsed().Nanoseconds())/float64(b.N*16), "ns/window")
}
