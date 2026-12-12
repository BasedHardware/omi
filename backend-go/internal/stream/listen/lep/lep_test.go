package lep_test

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

// vectors is the contract's golden data, shared with the Python receiver.
const vectors = "../../../../docs/contracts/testdata/listen-edge-v1"

type wireFrame struct {
	RecvUnixNano int64  `json:"recv_unix_ns"`
	RawHex       string `json:"raw_hex"`
	Claim        string `json:"claim"`
	PCMHex       string `json:"pcm_hex"`
}

type wireVAD struct {
	FirstWindowSample uint64    `json:"first_window_sample"`
	Probs             []float32 `json:"probs"`
}

type wireBatch struct {
	Kind   string      `json:"kind"`
	Gap    bool        `json:"flush_reason_gap"`
	Seq    uint32      `json:"seq"`
	Rate   uint32      `json:"rate"`
	Frames []wireFrame `json:"frames"`
	VAD    *wireVAD    `json:"vad"`
}

type batchVector struct {
	Description string     `json:"description"`
	Hex         string     `json:"hex"`
	Batch       *wireBatch `json:"batch"`
	Error       string     `json:"error"`
}

func load[T any](t *testing.T, pattern string) map[string]T {
	t.Helper()
	paths, err := filepath.Glob(filepath.Join(vectors, pattern))
	if err != nil || len(paths) == 0 {
		t.Fatalf("no vectors match %s: %v", pattern, err)
	}
	out := make(map[string]T, len(paths))
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		var v T
		dec := json.NewDecoder(bytes.NewReader(data))
		dec.DisallowUnknownFields()
		if err := dec.Decode(&v); err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		out[strings.TrimSuffix(filepath.Base(path), ".json")] = v
	}
	return out
}

func unhex(t *testing.T, s string) []byte {
	t.Helper()
	b, err := hex.DecodeString(s)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func (w *wireBatch) batch(t *testing.T) lep.Batch {
	t.Helper()
	b := lep.Batch{Gap: w.Gap, Seq: w.Seq, Rate: w.Rate}
	i := slices.IndexFunc(lep.Kinds(), func(k lep.Kind) bool { return k.String() == w.Kind })
	if i < 0 {
		t.Fatalf("unknown kind %q", w.Kind)
	}
	b.Kind = lep.Kinds()[i]
	for _, f := range w.Frames {
		b.Frames = append(b.Frames, lep.Frame{
			RecvUnixNano: f.RecvUnixNano, Raw: unhex(t, f.RawHex), Claim: []byte(f.Claim), PCM: unhex(t, f.PCMHex),
		})
	}
	if w.VAD != nil {
		b.VAD = lep.VAD{FirstWindowSample: w.VAD.FirstWindowSample, Probs: w.VAD.Probs}
	}
	return b
}

func sameBatch(t *testing.T, name string, got, want *lep.Batch) {
	t.Helper()
	if got.Kind != want.Kind || got.Gap != want.Gap || got.Seq != want.Seq || got.Rate != want.Rate ||
		len(got.Frames) != len(want.Frames) || got.VAD.FirstWindowSample != want.VAD.FirstWindowSample ||
		!slices.Equal(got.VAD.Probs, want.VAD.Probs) {
		t.Fatalf("%s: decoded %+v, want %+v", name, got, want)
	}
	for i := range got.Frames {
		g, w := got.Frames[i], want.Frames[i]
		if g.RecvUnixNano != w.RecvUnixNano || !bytes.Equal(g.Raw, w.Raw) || !bytes.Equal(g.Claim, w.Claim) ||
			!bytes.Equal(g.PCM, w.PCM) {
			t.Fatalf("%s: frame %d decoded %+v, want %+v", name, i, g, w)
		}
	}
}

func TestEveryValidVectorDecodesToItsBatchAndEncodesToItsExactBytes(t *testing.T) {
	t.Parallel()
	for name, v := range load[batchVector](t, "audio_batch/valid_*.json") {
		msg := unhex(t, v.Hex)
		want := v.Batch.batch(t)
		got, err := lep.Decode(msg)
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		sameBatch(t, name, &got, &want)
		for _, b := range []*lep.Batch{&want, &got} {
			encoded, err := lep.AppendBatch(nil, b)
			if err != nil || !bytes.Equal(encoded, msg) {
				t.Fatalf("%s: encoded %x, %v; want %x", name, encoded, err, msg)
			}
			if size, err := lep.Size(b); err != nil || size != len(msg) {
				t.Fatalf("%s: Size = %d, %v; want %d", name, size, err, len(msg))
			}
		}
	}
}

func TestEveryInvalidVectorIsRefusedWithItsErrorClass(t *testing.T) {
	t.Parallel()
	seen := make(map[lep.Fault]bool)
	for name, v := range load[batchVector](t, "audio_batch/invalid_*.json") {
		_, err := lep.Decode(unhex(t, v.Hex))
		e, ok := errors.AsType[*lep.FormatError](err)
		if !ok || e.Fault.String() != v.Error {
			t.Errorf("%s: Decode error %v, want %s", name, err, v.Error)
			continue
		}
		seen[e.Fault] = true
	}
	for _, f := range lep.Faults() {
		if !seen[f] && f != lep.FaultTooLarge {
			t.Errorf("no invalid vector exercises %s", f)
		}
	}
}

func TestEveryPrefixOfAValidBatchIsRefusedAsTruncated(t *testing.T) {
	t.Parallel()
	for name, v := range load[batchVector](t, "audio_batch/valid_*.json") {
		msg := unhex(t, v.Hex)
		for n := range len(msg) {
			_, err := lep.Decode(msg[:n])
			if e, ok := errors.AsType[*lep.FormatError](err); !ok || e.Fault != lep.FaultTruncated {
				t.Fatalf("%s: prefix of %d bytes gave %v, want truncated", name, n, err)
			}
		}
	}
}

func TestTheEncoderRefusesWhatTheDecoderRefusesAndLeavesTheBufferAlone(t *testing.T) {
	t.Parallel()
	raw := []byte{1, 2, 3}
	ok := func() lep.Batch {
		return lep.Batch{Rate: lep.RateWide, Frames: []lep.Frame{{Raw: raw, PCM: []byte{0, 0}}}}
	}
	cases := map[string]struct {
		edit func(*lep.Batch)
		want lep.Fault
	}{
		"no frames":                   {func(b *lep.Batch) { b.Frames = nil }, lep.FaultEmptyBatch},
		"rate 44100":                  {func(b *lep.Batch) { b.Rate = 44100 }, lep.FaultBadRate},
		"a kind outside the set":      {func(b *lep.Batch) { b.Kind = lep.Kind(9) }, lep.FaultUnknownFlags},
		"a tiny batch with a gap":     {func(b *lep.Batch) { b.Kind, b.Gap = lep.KindTiny, true }, lep.FaultFlagConflict},
		"a failed frame with PCM":     {func(b *lep.Batch) { b.Kind = lep.KindDecodeFailed }, lep.FaultLengthMismatch},
		"an audio frame of two bytes": {func(b *lep.Batch) { b.Frames[0].Raw = raw[:2] }, lep.FaultLengthMismatch},
		"VAD at 8 kHz": {func(b *lep.Batch) {
			b.Rate, b.VAD.Probs = lep.RateNarrow, []float32{0.5}
		}, lep.FaultBadVAD},
		"a probability above one": {func(b *lep.Batch) { b.VAD.Probs = []float32{1.01} }, lep.FaultBadVAD},
		"a raw frame over 64 KiB": {func(b *lep.Batch) {
			b.Frames[0].Raw = make([]byte, lep.MaxFrameBytes+1)
		}, lep.FaultTooLarge},
		"a claim over 64 KiB": {func(b *lep.Batch) {
			b.Frames[0].Claim = make([]byte, lep.MaxFrameBytes+1)
		}, lep.FaultTooLarge},
		"more frames than n can count": {func(b *lep.Batch) {
			b.Frames = slices.Repeat(b.Frames, lep.MaxFrames+1)
		}, lep.FaultTooLarge},
	}
	for name, c := range cases {
		b := ok()
		c.edit(&b)
		dst := []byte("kept")
		got, err := lep.AppendBatch(dst, &b)
		if e, isFormat := errors.AsType[*lep.FormatError](err); !isFormat || e.Fault != c.want {
			t.Errorf("%s: AppendBatch error %v, want %s", name, err, c.want)
		}
		if string(got) != "kept" {
			t.Errorf("%s: a refused batch changed the buffer to %q", name, got)
		}
		if _, err := lep.Size(&b); err == nil {
			t.Errorf("%s: Size accepted a batch AppendBatch refused", name)
		}
	}
	b := ok()
	if _, err := lep.AppendBatch(nil, &b); err != nil {
		t.Fatalf("the unedited batch was refused: %v", err)
	}
}

// Not parallel: AllocsPerRun counts every goroutine's allocations.
func TestAppendingIntoABufferWithRoomDoesNotAllocate(t *testing.T) {
	b := benchBatch()
	buf := make([]byte, 0, 64<<10)
	allocs := testing.AllocsPerRun(100, func() {
		var err error
		if buf, err = lep.AppendBatch(buf[:0], &b); err != nil {
			t.Fatal(err)
		}
	})
	if allocs != 0 {
		t.Fatalf("AppendBatch allocated %.0f times per batch into a buffer with room", allocs)
	}
}

func TestTheRulesLimitsAreTheWireLimits(t *testing.T) {
	t.Parallel()
	if rules.MaxFrameBytes != lep.MaxFrameBytes || rules.MaxFrames != lep.MaxFrames ||
		rules.MaxTinyBytes != lep.MaxTinyBytes || rules.BatchHeaderSize != lep.HeaderSize ||
		rules.FrameEntrySize != lep.FrameEntrySize {
		t.Fatal("a limit in rules disagrees with the LEP1 field it guards")
	}
}

// benchBatch is 40 ms of 16 kHz Opus: two 20 ms frames of 80 bytes, each with 640 samples.
func benchBatch() lep.Batch {
	frame := func(at int64) lep.Frame {
		return lep.Frame{RecvUnixNano: at, Raw: make([]byte, 80), PCM: make([]byte, 1280)}
	}
	return lep.Batch{Rate: lep.RateWide, Frames: []lep.Frame{frame(0), frame(20e6)}, VAD: lep.VAD{Probs: []float32{0.5}}}
}

func BenchmarkAppendBatch(b *testing.B) {
	batch := benchBatch()
	buf := make([]byte, 0, 64<<10)
	b.ReportAllocs()
	for b.Loop() {
		var err error
		if buf, err = lep.AppendBatch(buf[:0], &batch); err != nil {
			b.Fatal(err)
		}
	}
	b.SetBytes(int64(len(buf)))
}
