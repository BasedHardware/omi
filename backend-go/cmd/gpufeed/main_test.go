package main

import "testing"

func TestTrace(t *testing.T) {
	r, err := inputs(36, nil)
	if err != nil {
		t.Fatal(err)
	}
	seconds := 0
	for _, u := range r.units {
		seconds += u.Samples / 16000
	}
	if seconds != 1890 || jitter(1) != 1800 || jitter(2) != 374 {
		t.Fatal("benchmark trace drifted")
	}
}
