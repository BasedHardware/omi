package gpufeed

import (
	"encoding/binary"
	"slices"
	"testing"
	"time"
)

func TestCreditAndOrdering(t *testing.T) {
	for _, limits := range []Limits{{2, 1000000, 4, 1, time.Second}, {1800, 64000, 4, 1, time.Second}, {1800, 1000000, 2, 1, time.Second}} {
		units := []Unit{{1, 1, 16000, false}, {2, 1, 16000, true}, {3, 2, 16000, false}, {4, 3, 16000, false}}
		f, err := New(units, 1, limits)
		if err != nil {
			t.Fatal(err)
		}
		for _, id := range []uint64{1, 3, 0} {
			if u, _ := f.Claim(); u.ID != id {
				t.Fatalf("claim=%d want %d", u.ID, id)
			}
		}
		f.Ready(3, make([]byte, 32000), time.Now())
		if ids := f.Take(time.Now()); len(ids) != 1 || ids[0] != 3 {
			t.Fatal("slow fetch blocked ready unit")
		}
		if u, _ := f.Claim(); u.ID != 4 {
			t.Fatal("lost prefetch credit or overtook same owner")
		}
		f.Finish(1)
		if u, _ := f.Claim(); u.ID != 2 {
			t.Fatal("owner did not resume")
		}
	}
}

func TestFreshReservationBucketsAndExpiry(t *testing.T) {
	limits := DefaultLimits()
	limits.BatchSize = 1
	f, err := New([]Unit{{1, 1, 490000, false}, {2, 2, 2, false}, {3, 3, 4, true}}, 2, limits)
	if err != nil {
		t.Fatal(err)
	}
	t0 := time.Now()
	for _, id := range []uint64{3, 1, 2} {
		u, _ := f.Claim()
		if u.ID != id {
			t.Fatal("fresh claim was not reserved")
		}
		if id != 3 {
			f.Ready(id, make([]byte, u.Samples*2), t0)
		}
	}
	if ids := f.Take(time.Now()); ids[0] != 2 {
		t.Fatal("short duration bucket lost")
	}
	if len(f.Take(time.Now())) != 0 {
		t.Fatal("fresh reservation consumed")
	}
	f.Ready(3, make([]byte, 8), t0)
	if ids := f.Take(time.Now()); ids[0] != 3 {
		t.Fatal("fresh did not take reserved credit")
	}
	if id, _ := f.Expired(t0.Add(15 * time.Second)); id != 1 {
		t.Fatal("stale payload retained")
	}
}

func TestPCM(t *testing.T) {
	wav := []byte("RIFF\x28\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00\x02\x00\x10\x00data\x04\x00\x00\x00\x00\x80\xff\x7f")
	if pcm, err := PCM(wav, 2, true); err != nil || len(pcm) != 4 || binary.LittleEndian.Uint16(pcm) != 32768 {
		t.Fatal("wrong PCM")
	}
	for _, offset := range []int{0, 4, 8, 16, 20, 22, 24, 28, 32, 34, 36, 40} {
		bad := append([]byte(nil), wav...)
		bad[offset]++
		if _, err := PCM(bad, 2, true); err == nil {
			t.Fatalf("accepted bad WAV at %d", offset)
		}
	}
	if _, err := PCM(wav, 24, false); err != nil {
		t.Fatal(err)
	}
	if _, err := PCM(wav[:3], 2, false); err == nil {
		t.Fatal("accepted partial sample")
	}
}

func TestLongClipAgesAheadOfShortBucket(t *testing.T) {
	f, err := New([]Unit{{1, 1, 490000, true}, {2, 2, 1, true}}, 1, DefaultLimits())
	if err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	for i := range 2 {
		u, _ := f.Claim()
		f.Ready(u.ID, make([]byte, 2*u.Samples), start.Add(time.Duration(i)*time.Second))
	}
	if ids := f.Take(start.Add(8 * time.Second)); ids[0] != 1 {
		t.Fatal("long clip starved")
	}
}

func TestFlightCreditsAndShortDrain(t *testing.T) {
	var units []Unit
	for i := uint64(1); i <= 12; i++ {
		units = append(units, Unit{ID: i, Owner: i, Samples: 1, Fresh: true})
	}
	limits := DefaultLimits()
	limits.Bytes = 18
	f, err := New(units, 1, limits)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	for range 9 {
		u, ok := f.Claim()
		if !ok {
			t.Fatal("lost reservation")
		}
		f.Ready(u.ID, []byte{1, 2}, now)
	}
	if _, ok := f.Claim(); ok {
		t.Fatal("exceeded PCM budget")
	}
	ids := f.Take(now)
	if !slices.Equal(ids, []uint64{1, 2, 3, 4, 5, 6, 7, 8}) || len(f.Take(now)) != 0 {
		t.Fatal(ids)
	}
	for _, id := range ids {
		f.Finish(id)
	}
	f.ReleaseSlot(false)
	if ids = f.Take(now); !slices.Equal(ids, []uint64{9}) {
		t.Fatalf("ready tail stalled: %v", ids)
	}
	for _, n := range []int{0, 9} {
		limits.BatchSize = n
		if _, err = New(units, 1, limits); err == nil {
			t.Fatal("invalid flight limit")
		}
	}
}

func TestFlightPreservesFreshReservation(t *testing.T) {
	f, err := New([]Unit{{1, 1, 1, false}, {2, 2, 1, true}, {3, 3, 1, true}, {4, 4, 1, false}}, 2, DefaultLimits())
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	for range 4 {
		if _, ok := f.Claim(); !ok {
			t.Fatal("claim")
		}
	}
	f.Ready(1, []byte{0, 0}, now)
	if got := f.Take(now); !slices.Equal(got, []uint64{1}) {
		t.Fatal(got)
	}
	f.Ready(4, []byte{0, 0}, now)
	if got := f.Take(now); len(got) > 0 {
		t.Fatal("last slot stolen")
	}
	f.Ready(2, []byte{0, 0}, now)
	if got := f.Take(now); !slices.Equal(got, []uint64{2}) {
		t.Fatal(got)
	}
}
