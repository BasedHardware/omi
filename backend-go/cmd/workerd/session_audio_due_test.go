package main

import (
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

func TestAPieceDueForErasureIsNotSavedOnceStorageIsOnAgain(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='bss_a'", f.now) // It already owed a save.
	for i, off := range []bool{true, false} {
		if err := sessionprivacy.New(f.pool).Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Generation: int64(i + 1),
			Revision: time.Unix(int64(1000+i), 0), Refused: off, PurgeStaging: off}); err != nil {
			t.Fatal(err)
		}
	}
	if got := f.unsaved(); len(got) != 0 {
		t.Fatalf("a save is given pieces due for erasure: %v", got)
	}
	f.settle("", true)
	if f.slot() != nil {
		t.Fatal("pieces due for erasure keep their session owed")
	}
	sent := f.offers()
	f.publish("bss_a", 4)
	if len(*sent) != 0 || f.slot() != nil {
		t.Fatalf("a save is asked for with nothing to save: %+v", *sent)
	}
	key := f.add(200, 5) // Recorded since storage is on again.
	f.publish("bss_a", 5)
	if got := f.unsaved(); len(*sent) != 1 || !slices.Equal(got, []string{key}) {
		t.Fatalf("sent = %+v, unsaved = %v, want only %s", *sent, got, key)
	}
}
