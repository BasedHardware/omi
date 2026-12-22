//go:build cgo && silero

package silero

import (
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"testing"
)

func testModel(tb testing.TB) *Model {
	tb.Helper()
	data, err := os.ReadFile("../../../../backend/utils/stt/assets/silero_vad.onnx")
	if err != nil {
		tb.Fatal(err)
	}
	model, err := Open(data)
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(model.Close)
	return model
}

func TestMatchesPython(t *testing.T) {
	model := testModel(t)
	data, err := os.ReadFile("testdata/probabilities.json")
	if err != nil {
		t.Fatal(err)
	}
	var expected map[string][]float64
	if err := json.Unmarshal(data, &expected); err != nil {
		t.Fatal(err)
	}
	for name, want := range expected {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			fixture, err := os.ReadFile(filepath.Join("../opusdec/testdata", name+".json"))
			if err != nil {
				t.Fatal(err)
			}
			var decoded struct {
				Frames []struct {
					PCM []byte `json:"out"`
				} `json:"frames"`
			}
			if err := json.Unmarshal(fixture, &decoded); err != nil {
				t.Fatal(err)
			}
			var pcm []byte
			for _, frame := range decoded.Frames {
				pcm = append(pcm, frame.PCM...)
			}
			stream := model.Stream()
			var got []float32
			// Split mid-sample to exercise the same remainder handling as Python.
			for from := 0; from < len(pcm); from += 319 {
				end := min(from+319, len(pcm))
				first, probabilities, err := stream.Append(got, pcm[from:end])
				if err != nil || first != uint64(len(got)*window) {
					t.Fatalf("offset %d: first=%d err=%v", from, first, err)
				}
				got = probabilities
			}
			if len(got) != len(want) {
				t.Fatalf("got %d windows, want %d", len(got), len(want))
			}
			for i, prob := range got {
				if math.Abs(float64(prob)-want[i]) > 1e-4 || (prob > .5) != (want[i] > .5) {
					t.Fatalf("window %d: Go=%f Python=%f", i, prob, want[i])
				}
			}
		})
	}
}

func BenchmarkWindow(b *testing.B) {
	stream := testModel(b).Stream()
	pcm := make([]byte, 2*window)
	dst := make([]float32, 0, 1)
	b.ReportAllocs()
	for b.Loop() {
		if _, _, err := stream.Append(dst, pcm); err != nil {
			b.Fatal(err)
		}
	}
}
