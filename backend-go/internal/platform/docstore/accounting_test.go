package docstore

import "testing"

func TestCountReads(t *testing.T) {
	t.Parallel()
	for matches, want := range map[int64]int{0: 1, 1: 1, 999: 1, 1000: 1, 1001: 2, 2000: 2, 2001: 3} {
		if got := countReads(matches); got != want {
			t.Errorf("countReads(%d) = %d, want %d", matches, got, want)
		}
	}
}
