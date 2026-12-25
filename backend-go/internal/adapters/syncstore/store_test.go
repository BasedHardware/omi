package syncstore

import "testing"

func TestMonotonicEnd(t *testing.T) {
	old := map[string]any{"end_decided_at": 5.0, "pending_wals": int64(3), "end_at": 4.0}
	for _, d := range []float64{4, 5, 6} {
		next := newer(old, map[string]any{"end_decided_at": d, "pending_wals": int64(2)})
		if (next == nil) != (d < 5) || d == 5 && next["end_at"] != 4.0 {
			t.Fatal(next)
		}
	}
	if newer(old, old) != nil {
		t.Fatal("duplicate")
	}
}
