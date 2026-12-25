package main

import (
	"context"
	"encoding/json"
	"net/http"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

func TestAPieceDueForErasureIsNotSavedOnceStorageIsOnAgain(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 3)
	saved := f.unsaved()[0]
	f.settle("saved", false, saved)
	due := f.unsaved()
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='bss_a'", f.now) // It already owed a save.
	privacy := sessionprivacy.New(f.pool)
	for i, off := range []bool{true, false} {
		if err := privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Generation: int64(i + 1),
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
	// Their words can't turn the conversation's cloud sync on, before the erasure or after it.
	owned := func(keys ...string) bool {
		t.Helper()
		body, err := json.Marshal(map[string]any{"session": "bss_a", "keys": keys})
		if err != nil {
			t.Fatal(err)
		}
		code, reply := f.call("owner", sessionAudioOwnedPath, string(body))
		if code != http.StatusOK {
			t.Fatalf("owned = %d", code)
		}
		return reply.Owned
	}
	check := func(when string) {
		t.Helper()
		if got := f.unsaved(); len(got) != 0 {
			t.Fatalf("%s: a save is given %v", when, got)
		}
		if owned(due[0]) || owned(due[1]) || !owned(saved) {
			t.Fatalf("%s: owned = %v %v, saved = %v, want only the saved piece", when, owned(due[0]), owned(due[1]), owned(saved))
		}
	}
	check("due")
	for {
		worked, err := privacy.Purge(t.Context(), sessionprivacy.Eraser{Begin: noHold, Remove: func(context.Context, string, string) error { return nil }})
		if err != nil {
			t.Fatal(err)
		}
		if !worked {
			break
		}
	}
	check("erased")
	key := f.add(200, 5) // Recorded since storage is on again.
	f.publish("bss_a", 5)
	if got := f.unsaved(); len(*sent) != 1 || !slices.Equal(got, []string{key}) {
		t.Fatalf("sent = %+v, unsaved = %v, want only %s", *sent, got, key)
	}
}
