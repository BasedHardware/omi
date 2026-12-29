package rules

import (
	"slices"
	"testing"
	"time"
)

func TestFlushDebounce(t *testing.T) {
	start := time.Unix(100, 0)
	last := start.Add(9 * time.Second)
	if Flush(start.Add(18*time.Second), start, last).Due || !Flush(start.Add(19*time.Second), start, last).Due {
		t.Fatal("quiet period starts on the latest result")
	}
	last = start.Add(59 * time.Second)
	if !Flush(start.Add(time.Minute), start, last).Due || Flush(start, time.Time{}, last).Due {
		t.Fatal("dirty deadline or clean session decision is incorrect")
	}
}

func TestCaptureOrder(t *testing.T) {
	out := Rebuild([]Captured[string]{{"b", 2, "2"}, {"c", 1, "1c"}, {"a", 1, "1a"}})
	if !slices.Equal(out, []string{"1a", "1c", "2"}) {
		t.Fatal(out)
	}
	if got := SelectSession(60, 61, 10, []CaptureRange{{"z", 65, 66}, {"a", 64, 66}}); got != "a" {
		t.Fatal(got)
	}
}
