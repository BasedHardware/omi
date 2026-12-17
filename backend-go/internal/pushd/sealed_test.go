package pushd

import (
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"
)

type sealCase struct {
	Window Window
	// Python is commit_pcm_window's framed verdict: "" accepted.
	Python        string
	PythonStorage int
	// Unframed is the production path's verdict, which never checks frames.
	Unframed string
}

// sealCases reads testdata/window/golden.json's seal section: one synthetic window from
// append_window_run and its mutations, each with Python's verdicts.
func sealCases(t *testing.T) map[string]sealCase {
	t.Helper()
	type verdict struct {
		Error        *string `json:"error"`
		StorageCalls int     `json:"storage_calls"`
	}
	var golden struct {
		SampleRate int `json:"sample_rate"`
		Seal       map[string]struct {
			FirstSequence int64  `json:"first_sequence"`
			PCM           string `json:"pcm"`
			Frames        []struct {
				Sequence   int64   `json:"sequence"`
				ByteOffset int     `json:"byte_offset"`
				Bytes      int     `json:"bytes"`
				Start      float64 `json:"start"`
				Samples    int     `json:"samples"`
				GapBefore  bool    `json:"gap_before"`
				SHA256     string  `json:"sha256"`
			} `json:"frames"`
			Framed   verdict `json:"python_framed"`
			Unframed verdict `json:"python_unframed"`
		} `json:"seal"`
	}
	data, err := os.ReadFile("testdata/window/golden.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &golden); err != nil {
		t.Fatal(err)
	}
	text := func(v verdict) string {
		if v.Error == nil {
			return ""
		}
		return *v.Error
	}
	cases := make(map[string]sealCase, len(golden.Seal))
	for name, c := range golden.Seal {
		pcm, err := hex.DecodeString(c.PCM)
		if err != nil {
			t.Fatal(err)
		}
		frames := make([]CustodyFrame, 0, len(c.Frames))
		for _, f := range c.Frames {
			frames = append(frames, CustodyFrame(f))
		}
		cases[name] = sealCase{
			Window: Window{
				ConversationID: "c-seal", Start: 100, SampleRate: golden.SampleRate,
				SourceRoot: "0123456789abcdef0123456789abcdef", FirstSequence: c.FirstSequence,
				Frames: frames, PCM: pcm, TimelineV2: true,
			},
			Python: text(c.Framed), PythonStorage: c.Framed.StorageCalls, Unframed: text(c.Unframed),
		}
	}
	return cases
}

// Seal refuses every window Python's framed check refuses, for the same defect, and three
// more that pushd's buffer never makes. Python's production (unframed) path stores all of
// them, which is why pushd seals every window.
func TestSealRefusesWhatPythonsFrameCheckRefuses(t *testing.T) {
	t.Parallel()
	// The check Seal fails on, and whether Python's framed check also refuses.
	want := map[string]struct {
		reason        string
		pythonRefuses bool
	}{
		"valid":             {"", false},
		"byte_offset":       {"frame 1 byte offset", true},
		"frame_hash":        {"frame 2 digest", true},
		"pcm_byte":          {"frame 1 digest", true},
		"frame_samples":     {"frame 0 samples", true},
		"frame_missing":     {"frames cover 16 of 20 PCM bytes", true},
		"no_frames":         {"invalid custody window", true},
		"pcm_extra":         {"frames cover 20 of 22 PCM bytes", true},
		"pcm_short":         {"frame 2 past the PCM", true},
		"sequence_repeat":   {"frame 2 sequence", true},
		"sequence_hole":     {"frame 2 sequence", false},
		"first_sequence":    {"frame 0 sequence", false},
		"frame_bytes_field": {"frame 0 samples", false},
	}
	cases := sealCases(t)
	if len(cases) != len(want) {
		t.Fatalf("golden has %d seal cases, test names %d", len(cases), len(want))
	}
	for name, c := range cases {
		expect, ok := want[name]
		if !ok {
			t.Fatalf("golden case %q has no expectation", name)
		}
		if (c.Python != "") != expect.pythonRefuses || (c.Python != "" && c.PythonStorage != 0) || c.Unframed != "" {
			t.Fatalf("%s: Python framed=%q (storage %d), unframed=%q", name, c.Python, c.PythonStorage, c.Unframed)
		}
		sealed, err := Seal(c.Window)
		if expect.reason == "" {
			if err != nil || sealed.Verify() != nil {
				t.Fatalf("%s: Seal = %v", name, err)
			}
			continue
		}
		if !errors.Is(err, ErrCustodyWindow) || !strings.Contains(err.Error(), expect.reason) {
			t.Fatalf("%s: Seal = %v, want %q", name, err, expect.reason)
		}
		if verifyErr := sealed.Verify(); !errors.Is(verifyErr, ErrCustodyWindow) {
			t.Fatalf("%s: a refused seal verifies: %v", name, verifyErr)
		}
	}
}

// A sealed window shares its PCM and frames with the caller. Any change to them after Seal,
// including a frame field no digest covers, makes Verify refuse it; so does the zero value.
func TestVerifyRefusesAWindowMutatedAfterSealAndTheZeroValue(t *testing.T) {
	t.Parallel()
	if err := (SealedWindow{}).Verify(); !errors.Is(err, ErrCustodyWindow) {
		t.Fatalf("zero SealedWindow verifies: %v", err)
	}
	for name, mutate := range map[string]func(Window){
		"pcm byte":    func(w Window) { w.PCM[0] ^= 1 },
		"byte offset": func(w Window) { w.Frames[1].ByteOffset += 2 },
		"frame hash":  func(w Window) { w.Frames[2].SHA256 = strings.Repeat("0", 64) },
		"samples":     func(w Window) { w.Frames[0].Samples-- },
		"bytes":       func(w Window) { w.Frames[0].Bytes += 2 },
		"sequence":    func(w Window) { w.Frames[2].Sequence++ },
		"start":       func(w Window) { w.Frames[1].Start += 1e-9 },
		"gap":         func(w Window) { w.Frames[1].GapBefore = true },
		// The PCM changes and the frame digest follows it: the frames still match the PCM,
		// but not the PCM that was sealed.
		"pcm and frame digest": func(w Window) {
			w.PCM[0] ^= 1
			frame, err := NewCustodyFrame(w.Frames[0].Sequence, 0, w.PCM[:w.Frames[0].Bytes], w.Frames[0].Start, false)
			if err != nil {
				t.Fatal(err)
			}
			w.Frames[0] = frame
		},
	} {
		sealed, err := Seal(sealCases(t)["valid"].Window)
		if err != nil {
			t.Fatal(err)
		}
		mutate(sealed.Window())
		if err := sealed.Verify(); !errors.Is(err, ErrCustodyWindow) || !strings.Contains(err.Error(), "changed after seal") {
			t.Fatalf("%s: Verify after mutation = %v", name, err)
		}
	}
}

func TestSealBoundsTheFrameCount(t *testing.T) {
	t.Parallel()
	w := Window{SampleRate: 16000, SourceRoot: "root", PCM: make([]byte, 2*(maxCustodyFrames+1))}
	for i := range maxCustodyFrames + 1 {
		frame, err := NewCustodyFrame(int64(i), 2*i, w.PCM[2*i:2*i+2], float64(i)/16000, false)
		if err != nil {
			t.Fatal(err)
		}
		w.Frames = append(w.Frames, frame)
	}
	if _, err := Seal(w); !errors.Is(err, ErrCustodyWindow) || !strings.Contains(err.Error(), "4097 frames") {
		t.Fatalf("Seal of %d frames = %v", len(w.Frames), err)
	}
	w.Frames, w.PCM = w.Frames[:maxCustodyFrames], w.PCM[:2*maxCustodyFrames]
	if _, err := Seal(w); err != nil {
		t.Fatalf("Seal of %d frames = %v", maxCustodyFrames, err)
	}
}
