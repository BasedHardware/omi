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

// owned asks whether the pieces may turn the conversation's cloud sync on.
func (f sessionAudioFixture) owned(keys ...string) bool {
	f.t.Helper()
	body, err := json.Marshal(map[string]any{"session": "bss_a", "keys": keys})
	if err != nil {
		f.t.Fatal(err)
	}
	code, reply := f.call("owner", sessionAudioOwnedPath, string(body))
	if code != http.StatusOK {
		f.t.Fatalf("owned = %d", code)
	}
	return reply.Owned
}

// erase carries out every erasure that is due.
func (f sessionAudioFixture) erase(privacy sessionprivacy.Store) {
	f.t.Helper()
	eraser := sessionprivacy.Eraser{Begin: noHold, Remove: func(context.Context, string, string) error { return nil }}
	for worked := true; worked; {
		var err error
		if worked, err = privacy.Purge(f.t.Context(), eraser); err != nil {
			f.t.Fatal(err)
		}
	}
}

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
	check := func(when string) {
		t.Helper()
		if got := f.unsaved(); len(got) != 0 {
			t.Fatalf("%s: a save is given %v", when, got)
		}
		if f.owned(due[0]) || f.owned(due[1]) || !f.owned(saved) {
			t.Fatalf("%s: owned = %v %v, saved = %v, want only the saved piece", when, f.owned(due[0]), f.owned(due[1]), f.owned(saved))
		}
	}
	check("due")
	f.erase(privacy)
	// Nothing else says why these pieces have no object.
	var states []string
	if err := f.pool.QueryRow(t.Context(), "SELECT array_agg(audio_state) FROM session_chunks WHERE chunk_key=ANY($1)", due).Scan(&states); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(states, []string{"sync_off", "sync_off"}) {
		t.Fatalf("erased pieces are settled as %v", states)
	}
	check("erased")
	// A save that was out all the while answers for the erased pieces.
	for _, state := range []string{"no_retained_text", "conflict", "row_sync_off", "unlisted_card", "staged_missing"} {
		f.settle(state, true, due...)
		check(state)
	}
	key := f.add(200, 5) // Recorded since storage is on again.
	f.publish("bss_a", 5)
	if got := f.unsaved(); len(*sent) != 1 || !slices.Equal(got, []string{key}) {
		t.Fatalf("sent = %+v, unsaved = %v, want only %s", *sent, got, key)
	}
}

// An erasure from before pieces were settled as sync_off leaves no state, only a piece without an object.
func TestAPieceErasedWithoutAStateIsNeitherSavedNorOwned(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	keys := f.unsaved()
	f.exec("UPDATE session_chunks SET object_uri=NULL,object_generation=NULL WHERE chunk_key=$1", keys[0])
	if got := f.unsaved(); !slices.Equal(got, keys[1:]) {
		t.Fatalf("unsaved = %v, want only %v", got, keys[1:])
	}
	if f.owned(keys[0]) || !f.owned(keys[1]) {
		t.Fatalf("owned = %v %v, want only the piece with an object", f.owned(keys[0]), f.owned(keys[1]))
	}
	f.settle("saved", true, keys[1])
	if f.slot() != nil {
		t.Fatal("an erased piece keeps its session owed")
	}
}
