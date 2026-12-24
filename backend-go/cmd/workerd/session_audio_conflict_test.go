package main

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

func TestAudioConflictIsAskedForOncePerRetryUntilSettled(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	sent := f.offers()
	keys := f.unsaved()
	check := func(after time.Duration, want int) {
		t.Helper()
		got, err := f.s.OverdueAudio(t.Context(), f.now.Add(after))
		if err != nil || len(got) != want {
			t.Fatalf("after %v got %v, %v, want %d", after, got, err, want)
		}
	}
	f.settle("conflict", true, keys...)
	if len(*sent) != 0 {
		t.Fatal("an unresolved conflict must not loop immediately")
	}
	check(time.Minute, 0)
	check(sessionstore.AudioRetry, 1)
	f.settle("staged_missing", true, keys...)
	check(time.Hour, 0)
}
