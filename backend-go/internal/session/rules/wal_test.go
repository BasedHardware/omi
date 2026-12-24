package rules

import (
	"bytes"
	"crypto/rand"
	"slices"
	"testing"
)

func TestSharedWAL(t *testing.T) {
	pcm := make([]byte, 6*WALRate)
	rand.Read(pcm)
	a, b, c := pcm[:2*WALRate], pcm[2*WALRate:4*WALRate], pcm[4*WALRate:]
	for _, tc := range []struct {
		name         string
		input, prior []byte
		offset       int
		want         []WALRange
	}{
		{"full", b, pcm, -WALRate, []WALRange{{0, WALRate}}},
		{"rounded clock", pcm[2*WALRate:], pcm[WALRate : 4*WALRate], -WALRate, []WALRange{{0, WALRate}}},
		{"middle", pcm, b, WALRate, []WALRange{{WALRate, 2 * WALRate}}},
		{"different", a, c, 0, nil},
		{"constant", make([]byte, len(a)), make([]byte, len(a)), 0, nil},
		{"ambiguous", bytes.Repeat(a, 2), a, 0, nil},
		{"shift changes", bytes.Join([][]byte{a, b, c}, nil), bytes.Join([][]byte{a, c}, nil), 0, nil},
		{"far away", b, b, 2 * WALRate, nil},
	} {
		if got := SharedWAL(tc.input, tc.prior, tc.offset); !slices.Equal(got, tc.want) {
			t.Errorf("%s: %v, want %v", tc.name, got, tc.want)
		}
	}
	changed := bytes.Clone(pcm)
	changed[2*WALRate+1] ^= 1
	got := UncoveredWAL(3*WALRate, SharedWAL(changed, pcm, 0))
	if !slices.Equal(got, []WALRange{{WALRate, WALRate + 1}}) {
		t.Fatalf("changed sample: %v", got)
	}
	if keep := UncoveredWAL(10, []WALRange{{4, 9}, {0, 6}, {9, 10}}); len(keep) != 0 {
		t.Fatalf("union: %v", keep)
	}
}
