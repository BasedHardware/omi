package recordaudio

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"math"
	"slices"
	"testing"
)

func TestClock(t *testing.T) {
	const base = 1700000000.
	var disagreement bool
	for i := 1; i < 1000; i++ {
		capture := base + float64(i)/rate
		end := capture + 3./rate
		finish := math.Round((end+.1)*1e6) / 1e6
		if (base+float64(i+3)/rate+.1 >= finish) != (end+.1 >= finish) {
			disagreement = true
		}
		for _, ms := range []int{0, 99, 100, 101} {
			f := math.Round((end+float64(ms)/1000)*1e6) / 1e6
			for _, tail := range []Tail{{Snapshot: f}, {Current: f}} {
				a := assembler{}
				if a.add(base, make([]byte, 2*i)) != nil || a.add(capture, make([]byte, 6)) != nil || tail.valid(a.end) != (end+.1 >= f) {
					t.Fatalf("offset %d finish %.9f", i, f)
				}
			}
		}
	}
	if !disagreement {
		t.Fatal("clock control never failed")
	}
}

func TestOverlapAndGap(t *testing.T) {
	var out [][]byte
	a := assembler{emit: func(_ float64, b []byte) error { out = append(out, b); return nil }}
	for _, x := range []struct {
		start float64
		data  []byte
	}{
		{0, []byte{1, 0, 2, 0}}, {1. / rate, []byte{8, 0, 3, 0}},
	} {
		if err := a.add(x.start, x.data); err != nil {
			t.Fatal(err)
		}
	}
	for _, stamp := range []float64{4. / rate, 30 + 3./rate, 61} {
		if a.add(stamp, []byte{4, 0}) == nil {
			t.Fatal("accepted gap", stamp)
		}
	}
	if a.flush() != nil || len(out) != 1 || !bytes.Equal(out[0], []byte{1, 0, 2, 0, 3, 0}) {
		t.Fatal("trim or gap")
	}
	if a.add(0, []byte{0, 0}) == nil {
		t.Fatal("overlap exceeds prior object")
	}
}

func TestTwoHours(t *testing.T) {
	block := make([]byte, 60*rate*2)
	walk := func(_ context.Context, _, _ string, add func(string, string, int64, int64, float64, []byte) error) error {
		for i := range 120 {
			if err := add("bucket", "pack", int64(i+1), 1, float64(i*60), block); err != nil {
				return err
			}
		}
		return nil
	}
	n := 0
	summary, err := Read(t.Context(), walk, "owner", "record", Tail{Current: 7200}, func(at float64, data []byte) error {
		if len(data) != maxFrames*2 || at != float64(n*1800) {
			t.Fatal("unexpected part")
		}
		n++
		return nil
	})
	if err != nil || n != 4 || summary.DurationSeconds != 7200 || len(summary.Pieces) != 120 || summary.PCMBytes != 7200*32000 {
		t.Fatal(err, n)
	}
}

func TestLimits(t *testing.T) {
	a := assembler{emit: func(float64, []byte) error { return nil }}
	for i := range maxRefs + 1 {
		if (a.add(float64(i)/rate, []byte{0, 0}) == nil) != (i < maxRefs) {
			t.Fatal(i)
		}
	}
	a = assembler{emit: a.emit}
	for i := range maxUnits + 1 {
		if (a.add(float64(i)/rate, []byte{0, 0}) == nil && a.flush() == nil) != (i < maxUnits) {
			t.Fatal(i)
		}
	}
	if (Tail{RawGap: true}).valid(999) {
		t.Fatal("partial")
	}
}

func TestStrictOverlap(t *testing.T) {
	for _, tc := range []struct {
		pcm []byte
		ok  bool
	}{
		{[]byte{1, 0}, false}, {[]byte{1, 0, 3, 0}, false}, {[]byte{1, 0, 2, 0, 3, 0}, true},
	} {
		a := assembler{strict: true}
		if err := a.add(1, []byte{1, 0, 2, 0}); err != nil {
			t.Fatal(err)
		}
		if (a.add(1, tc.pcm) == nil) != tc.ok {
			t.Fatal(tc)
		}
	}
}

func TestParitySummary(t *testing.T) {
	for _, missing := range []bool{true, false} {
		walk := func(_ context.Context, _, _ string, add func(string, string, int64, int64, float64, []byte) error) error {
			for i, path := range []string{"a", "b", "c"} {
				if missing && i == 1 {
					continue
				}
				if err := add("b", path, int64(i+1), 1, float64(i)/rate, []byte{byte(i + 1), 0}); err != nil {
					return err
				}
			}
			return nil
		}
		s, err := Read(t.Context(), walk, "u", "r", Tail{}, func(float64, []byte) error { return nil })
		if missing {
			if err == nil || s.PCMBytes != 0 {
				t.Fatal("missing middle passed", s)
			}
			continue
		}
		want := sha256.Sum256([]byte{1, 0, 2, 0, 3, 0})
		if err != nil || s.PCMBytes != 6 || s.DurationSeconds != 3./rate || s.PCMSHA256 != hex.EncodeToString(want[:]) || !slices.Equal(s.Pieces, []Piece{{"b", "a", 1, 1}, {"b", "b", 2, 1}, {"b", "c", 3, 1}}) {
			t.Fatal(s, err)
		}
		first, err := s.Digest()
		if err != nil {
			t.Fatal(err)
		}
		s.Pieces[1].Generation++
		second, err := s.Digest()
		if err != nil || first == second {
			t.Fatal("generation not bound")
		}
	}
}
