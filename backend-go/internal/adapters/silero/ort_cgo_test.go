//go:build cgo && onnxruntime

package silero_test

import (
	"errors"
	"math"
	"slices"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/silero"
)

// maxProbDelta is the edge RFC's parity bound (§4): |p_go - p_python| per window.
const maxProbDelta = 1e-4

func openModel(tb testing.TB, m fixtureManifest) *silero.Model {
	tb.Helper()
	b, err := silero.ReadModel(modelPath(tb, m))
	if err != nil {
		tb.Fatal(err)
	}
	model, err := silero.NewModel(b)
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if err := model.Close(); err != nil {
			tb.Error(err)
		}
	})
	return model
}

// scoreCase frames a fixture in its recorded chunks and scores each chunk's windows on s, as
// the edge does per batch.
func scoreCase(tb testing.TB, s *silero.Stream, c fixture) []float32 {
	tb.Helper()
	var f silero.WindowFramer
	var buf, probs []float32
	offset := 0
	for _, size := range c.Chunks {
		w := f.Append(buf, c.pcm[offset:offset+size])
		var err error
		if probs, err = s.AppendProbs(probs, w.Samples); err != nil {
			tb.Fatal(err)
		}
		buf = w.Samples
		offset += size
	}
	return probs
}

type parity struct {
	maxDelta          float64
	decisionsDiffer   int
	nearThresholdSeen int
}

func compare(c fixture, got []float32) parity {
	var r parity
	for i, want := range c.Probs {
		r.maxDelta = max(r.maxDelta, math.Abs(float64(got[i])-want))
		if silero.Speech(got[i]) != (want > silero.Threshold) {
			r.decisionsDiffer++
		}
		if math.Abs(want-silero.Threshold) < 0.05 {
			r.nearThresholdSeen++
		}
	}
	return r
}

func TestProbabilitiesMatchPythonWithinTolerance(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	model := openModel(t, m)
	t.Logf("go: onnxruntime %s; fixtures: onnxruntime %s on %s/%s", silero.Version(), m.Onnxruntime, m.System, m.Machine)
	var mu sync.Mutex
	var overall parity
	windows := 0
	// Runs after every case: the cases share one model and run at once, as sessions do.
	t.Cleanup(func() {
		t.Logf("all cases: %d windows, max |dp| %.3g, %d decisions differ, %d windows within 0.05 of the threshold",
			windows, overall.maxDelta, overall.decisionsDiffer, overall.nearThresholdSeen)
	})
	for _, c := range m.Cases {
		t.Run(c.Name, func(t *testing.T) {
			t.Parallel()
			got := scoreCase(t, model.NewStream(), c)
			if len(got) != len(c.Probs) {
				t.Fatalf("scored %d windows, Python %d", len(got), len(c.Probs))
			}
			r := compare(c, got)
			t.Logf("%d windows, max |dp| %.3g, %d decisions differ", len(got), r.maxDelta, r.decisionsDiffer)
			if r.maxDelta > maxProbDelta || r.decisionsDiffer > 0 {
				t.Fatalf("max |dp| %.3g (bound %g), %d decisions at %v differ", r.maxDelta, maxProbDelta, r.decisionsDiffer, silero.Threshold)
			}
			mu.Lock()
			defer mu.Unlock()
			overall.maxDelta = max(overall.maxDelta, r.maxDelta)
			overall.decisionsDiffer += r.decisionsDiffer
			overall.nearThresholdSeen += r.nearThresholdSeen
			windows += len(got)
		})
	}
}

func TestStreamsOnOneModelKeepTheirOwnState(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	model := openModel(t, m)
	a, b := m.Cases[len(m.Cases)-1], m.Cases[len(m.Cases)-2]
	wa, _, _ := frameCase(a)
	wb, _, _ := frameCase(b)
	sa, sb := model.NewStream(), model.NewStream()
	var pa, pb []float32
	// Alternate windows between two sessions: neither may see the other's state or context.
	for i := 0; i < len(wa) || i < len(wb); i += silero.WindowSamples {
		var err error
		if i < len(wa) {
			if pa, err = sa.AppendProbs(pa, wa[i:i+silero.WindowSamples]); err != nil {
				t.Fatal(err)
			}
		}
		if i < len(wb) {
			if pb, err = sb.AppendProbs(pb, wb[i:i+silero.WindowSamples]); err != nil {
				t.Fatal(err)
			}
		}
	}
	for _, r := range []struct {
		c   fixture
		got []float32
	}{{a, pa}, {b, pb}} {
		if p := compare(r.c, r.got); p.maxDelta > maxProbDelta || p.decisionsDiffer > 0 {
			t.Fatalf("%s interleaved: max |dp| %.3g, %d decisions differ", r.c.Name, p.maxDelta, p.decisionsDiffer)
		}
	}
}

// The fixtures would catch a stream that lost its state: scoring each window from a fresh
// state moves probabilities far past the bound.
func TestFixturesDetectAStreamThatDropsItsState(t *testing.T) {
	t.Parallel()
	m := loadManifest(t)
	model := openModel(t, m)
	c := m.Cases[slices.IndexFunc(m.Cases, func(c fixture) bool { return c.Name == "speech_libri" })]
	windows, _, _ := frameCase(c)
	var got []float32
	for i := 0; i < len(windows); i += silero.WindowSamples {
		p, err := model.NewStream().Prob(windows[i : i+silero.WindowSamples])
		if err != nil {
			t.Fatal(err)
		}
		got = append(got, p)
	}
	if r := compare(c, got); r.maxDelta < 100*maxProbDelta {
		t.Fatalf("stateless scoring stayed within %.3g of Python: the fixtures do not exercise state", r.maxDelta)
	}
}

func TestNewModelRefusesAnUnpinnedModel(t *testing.T) {
	t.Parallel()
	b, err := silero.ReadModel(modelPath(t, loadManifest(t)))
	if err != nil {
		t.Fatal(err)
	}
	b[len(b)/3] ^= 0x40
	var mismatch *silero.ChecksumError
	if _, err := silero.NewModel(b); !errors.As(err, &mismatch) {
		t.Fatalf("got %v, want *ChecksumError", err)
	}
}

func TestCloseIsIdempotentAndLaterWindowsAreRefused(t *testing.T) {
	t.Parallel()
	model := openModel(t, loadManifest(t))
	s := model.NewStream()
	window := make([]float32, silero.WindowSamples)
	if _, err := s.Prob(window); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := model.Close(); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := s.Prob(window); !errors.Is(err, silero.ErrClosed) {
		t.Fatalf("after Close: got %v, want ErrClosed", err)
	}
}

func speechWindows(b *testing.B) (*silero.Model, []float32) {
	b.Helper()
	m := loadManifest(b)
	c := m.Cases[slices.IndexFunc(m.Cases, func(c fixture) bool { return c.Name == "speech_libri" })]
	windows, _, _ := frameCase(c)
	return openModel(b, m), windows
}

// BenchmarkVADWindow is one session scoring speech: ns/op is ns per 32 ms window.
func BenchmarkVADWindow(b *testing.B) {
	model, windows := speechWindows(b)
	s := model.NewStream()
	n := len(windows) / silero.WindowSamples
	b.ReportAllocs()
	i := 0
	for b.Loop() {
		w := windows[(i%n)*silero.WindowSamples:][:silero.WindowSamples]
		if _, err := s.Prob(w); err != nil {
			b.Fatal(err)
		}
		i++
	}
}

// BenchmarkVADWindowParallel is GOMAXPROCS sessions on one model: ns/op is wall time per
// window across all of them, so windows/s per core = 1e9 / (ns/op × GOMAXPROCS).
func BenchmarkVADWindowParallel(b *testing.B) {
	model, windows := speechWindows(b)
	n := len(windows) / silero.WindowSamples
	b.ReportAllocs()
	b.RunParallel(func(pb *testing.PB) {
		s := model.NewStream()
		i := 0
		for pb.Next() {
			w := windows[(i%n)*silero.WindowSamples:][:silero.WindowSamples]
			if _, err := s.Prob(w); err != nil {
				b.Error(err)
				return
			}
			i++
		}
	})
}
