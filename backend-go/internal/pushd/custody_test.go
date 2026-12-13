package pushd

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"maps"
	"math"
	"os"
	"strconv"
	"testing"
)

// golden is testdata/custody/golden.json, written by generate.py from the real Python
// functions: audio_custody_ack_frame, commit_pcm_window, append_window_run and provenance.
type golden struct {
	Ack                string            `json:"ack"`
	AckNone            string            `json:"ack_none"`
	Floats             [][2]string       `json:"floats"`
	FloorDiv           [][2]string       `json:"floordiv"`
	Name               string            `json:"name"`
	NameUnlinked       string            `json:"name_unlinked"`
	Capture            map[string]any    `json:"capture"`
	CaptureUnlinked    map[string]any    `json:"capture_unlinked"`
	Manifest           string            `json:"manifest"`
	MediaProvenance    map[string]string `json:"media_provenance"`
	ManifestProvenance map[string]string `json:"manifest_provenance"`
}

func loadGolden(t *testing.T) golden {
	t.Helper()
	raw, err := os.ReadFile("testdata/custody/golden.json")
	if err != nil {
		t.Fatal(err)
	}
	var g golden
	if err := json.Unmarshal(raw, &g); err != nil {
		t.Fatal(err)
	}
	return g
}

// pyHex parses Python's float.hex().
func pyHex(t *testing.T, s string) float64 {
	t.Helper()
	f, err := strconv.ParseFloat(s, 64)
	if err != nil {
		t.Fatalf("float.hex %q: %v", s, err)
	}
	return f
}

func goldenReceipt() Receipt {
	return Receipt{
		Bucket: "private-bucket", Path: "raw-live/uid-1/conv-1/481611/0/root/7/abc.bin.enc",
		Generation: "1733800000123456", SHA256: string(bytes.Repeat([]byte("a"), 64)),
		ManifestPath:       "audio-outbox/uid-1/conv-1/481611/0/root/7/bcd.bin.enc",
		ManifestGeneration: "1733800000123999", ManifestSHA256: string(bytes.Repeat([]byte("b"), 64)),
		PCMSHA256: string(bytes.Repeat([]byte("c"), 64)), ConversationID: "conv-é\U0001F600",
		Start: 1733800000.5, Samples: 16000, SampleRate: 16000,
	}
}

func TestAudioCustodyAckIsByteIdenticalToPython(t *testing.T) {
	t.Parallel()
	g := loadGolden(t)
	got, err := AudioCustodyAckFrame(goldenReceipt())
	if err != nil || hex.EncodeToString(got) != g.Ack {
		t.Fatalf("203 frame differs from Python:\n got %s\nwant %s (%v)", hex.EncodeToString(got), g.Ack, err)
	}
	none := goldenReceipt()
	none.PCMSHA256, none.ConversationID, none.Start = "", "", 1733800000.0
	got, err = AudioCustodyAckFrame(none)
	if err != nil || hex.EncodeToString(got) != g.AckNone {
		t.Fatalf("203 frame with None fields differs from Python:\n got %s\nwant %s (%v)", hex.EncodeToString(got), g.AckNone, err)
	}
	bad := goldenReceipt()
	bad.Start = math.NaN()
	if _, nanErr := AudioCustodyAckFrame(bad); !errors.Is(nanErr, ErrNotFinite) {
		t.Fatalf("allow_nan=False must refuse NaN, got %v", nanErr)
	}
}

func TestFloatReprAndFloorDivisionMatchPython(t *testing.T) {
	t.Parallel()
	g := loadGolden(t)
	for _, pair := range g.Floats {
		got, err := PyFloat(pyHex(t, pair[0]))
		if err != nil || got != pair[1] {
			t.Errorf("repr(%s) = %q, want %q (%v)", pair[0], got, pair[1], err)
		}
	}
	for _, pair := range g.FloorDiv {
		if got := strconv.FormatInt(int64(PyFloorDiv(pyHex(t, pair[0]), 3600)), 10); got != pair[1] {
			t.Errorf("int(%s // 3600) = %s, want %s", pair[0], got, pair[1])
		}
	}
}

// goldenWindow rebuilds the window generate.py committed: two runs, the second after a gap.
func goldenWindow(t *testing.T) Window {
	t.Helper()
	pcm1 := make([]byte, 0, 512)
	for range 2 {
		for i := range 256 {
			pcm1 = append(pcm1, byte(i))
		}
	}
	pcm2 := bytes.Repeat([]byte{7, 1}, 300)
	f1, err := NewCustodyFrame(7, 0, pcm1, 1733800000.5, false)
	if err != nil {
		t.Fatal(err)
	}
	f2, err := NewCustodyFrame(8, len(pcm1), pcm2, 1733800000.516, true)
	if err != nil {
		t.Fatal(err)
	}
	return Window{
		ConversationID: "conv-1", Start: 1733800000.5, SampleRate: 16000, SourceRoot: "feedfacecafe",
		FirstSequence: 7, Frames: []CustodyFrame{f1, f2}, PCM: append(pcm1, pcm2...), TimelineV2: true,
	}
}

func TestCustodyNameCaptureManifestAndProvenanceMatchPython(t *testing.T) {
	t.Parallel()
	g := loadGolden(t)
	w := goldenWindow(t)
	if err := w.Validate(); err != nil {
		t.Fatal(err)
	}
	if w.ObjectName() != g.Name {
		t.Fatalf("name = %q, want %q", w.ObjectName(), g.Name)
	}
	if got := decodeMembers(t, w.Capture()); !maps.EqualFunc(got, g.Capture, jsonEqual) {
		t.Fatalf("capture = %v, want %v", got, g.Capture)
	}
	media := MediaRef{Bucket: "private-bucket", Path: "raw-live/uid-1/x.bin.enc", Generation: "42", SHA256: w.PCMSHA256()}
	manifest, err := Manifest(media, w.Capture(), w.Frames)
	if err != nil || string(manifest) != g.Manifest {
		t.Fatalf("manifest bytes differ from Python:\n got %s\nwant %s (%v)", manifest, g.Manifest, err)
	}
	provenance, err := Provenance(w.PCM, w.Capture(), true)
	if err != nil || !maps.Equal(provenance, g.MediaProvenance) {
		t.Fatalf("media metadata = %v, want %v (%v)", provenance, g.MediaProvenance, err)
	}
	provenance, err = Provenance(manifest, ManifestSupplied(""), false)
	if err != nil || !maps.Equal(provenance, g.ManifestProvenance) {
		t.Fatalf("manifest metadata = %v, want %v (%v)", provenance, g.ManifestProvenance, err)
	}

	unlinked := Window{
		Start: 7199.75, SampleRate: 8000, SourceRoot: "root2", FirstSequence: 0,
		Frames: w.Frames[1:], PCM: bytes.Repeat([]byte{7, 1}, 300),
	}
	if unlinked.ObjectName() != g.NameUnlinked {
		t.Fatalf("unlinked name = %q, want %q", unlinked.ObjectName(), g.NameUnlinked)
	}
	if got := decodeMembers(t, unlinked.Capture()); !maps.EqualFunc(got, withSchema(g.CaptureUnlinked), jsonEqual) {
		t.Fatalf("unlinked capture = %v, want %v", got, g.CaptureUnlinked)
	}
}

func TestCustodyWindowRefusesWhatPythonRefusesAndPathEscapes(t *testing.T) {
	t.Parallel()
	base := goldenWindow(t)
	for name, mutate := range map[string]func(*Window){
		"empty":        func(w *Window) { w.PCM = nil },
		"odd":          func(w *Window) { w.PCM = w.PCM[:3] },
		"no frames":    func(w *Window) { w.Frames = nil },
		"rate":         func(w *Window) { w.SampleRate = 0 },
		"slash cid":    func(w *Window) { w.ConversationID = "a/b" },
		"dotdot cid":   func(w *Window) { w.ConversationID = ".." },
		"empty root":   func(w *Window) { w.SourceRoot = "" },
		"slash root":   func(w *Window) { w.SourceRoot = "x/y" },
		"negative seq": func(w *Window) { w.FirstSequence = -1 },
	} {
		w := base
		mutate(&w)
		if err := w.Validate(); !errors.Is(err, ErrCustodyWindow) {
			t.Errorf("%s: Validate() = %v, want ErrCustodyWindow", name, err)
		}
	}
	if _, err := NewCustodyFrame(0, 0, []byte{1}, 0, false); !errors.Is(err, ErrCustodyWindow) {
		t.Fatal("an odd PCM run must be refused at the buffer edge")
	}
	if got := ArchivePath(CustodyMediaPrefix, "u", "n", "d", false); got != "raw-live/u/n/d.bin" {
		t.Fatalf("plain path = %q", got)
	}
}

// withSchema adds custody_schema, which commit_capture adds after commit_pcm_window.
func withSchema(m map[string]any) map[string]any {
	out := maps.Clone(m)
	out["custody_schema"] = CustodySchema
	return out
}

func decodeMembers(t *testing.T, members []JSONMember) map[string]any {
	t.Helper()
	raw, err := JObject(members...).Encode(JSONStyle{})
	if err != nil {
		t.Fatal(err)
	}
	var out map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func jsonEqual(a, b any) bool {
	x, errA := json.Marshal(a)
	y, errB := json.Marshal(b)
	return errA == nil && errB == nil && bytes.Equal(x, y)
}
