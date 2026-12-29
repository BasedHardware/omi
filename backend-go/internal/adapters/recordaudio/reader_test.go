package recordaudio

import (
	"bytes"
	"context"
	"math"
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
				if a.add(base, []byte{1, 0}) != nil || a.add(capture, make([]byte, 6)) != nil || tail.valid(a.end) != (end+.1 >= f) {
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
		{0, []byte{1, 0, 2, 0}}, {1. / rate, []byte{8, 0, 3, 0}}, {30 + 3./rate, []byte{4, 0}}, {60 + 5./rate, []byte{5, 0}},
	} {
		if err := a.add(x.start, x.data); err != nil {
			t.Fatal(err)
		}
	}
	if a.flush() != nil || len(out) != 2 || !bytes.Equal(out[0][:6], []byte{1, 0, 2, 0, 3, 0}) || !bytes.Equal(out[0][6:len(out[0])-2], make([]byte, 30*rate*2)) {
		t.Fatal("trim or gap")
	}
	if a.add(0, []byte{0, 0}) == nil {
		t.Fatal("overlap exceeds prior object")
	}
}

func TestTwoHours(t *testing.T) {
	block := make([]byte, 60*rate*2)
	walk := func(_ context.Context, _, _ string, add func(float64, []byte) error) error {
		for i := range 120 {
			if err := add(float64(i*60), block); err != nil {
				return err
			}
		}
		return nil
	}
	n := 0
	err := Read(t.Context(), walk, "owner", "record", Tail{Current: 7200}, func(at float64, data []byte) error {
		if len(data) != maxFrames*2 || at != float64(n*1800) {
			t.Fatal("unexpected part")
		}
		n++
		return nil
	})
	if err != nil || n != 4 {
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
		if (a.add(float64(i*31), []byte{0, 0}) == nil) != (i < maxUnits) {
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
