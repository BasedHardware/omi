package main

import (
	"context"
	"encoding/json"
	"net/http"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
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
	t.Parallel()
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

func TestAudioFromBeforeStorageWentOffIsSavedOnceItIsOnAgain(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	f.seed("other", "bss_b", "conv-b", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now)
	keys := f.unsaved()
	privacy := sessionprivacy.New(f.pool)
	switched := f.now.Add(time.Hour)
	set := func(on bool) {
		t.Helper()
		switched = switched.Add(time.Second)
		if err := privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: switched, PurgeStaging: !on}); err != nil {
			t.Fatal(err)
		}
		f.erase(privacy)
	}
	claim := func(at time.Time) (ids []string) {
		t.Helper()
		targets, _, err := f.s.ClaimAudio(t.Context(), at, 8)
		if err != nil {
			t.Fatal(err)
		}
		for _, target := range targets {
			ids = append(ids, target.ID)
		}
		slices.Sort(ids)
		return ids
	}
	// While it is off nothing asks for a save, others are not held back, and nothing counts as overdue.
	set(false)
	if got := claim(f.now); !slices.Equal(got, []string{"bss_b"}) {
		t.Fatalf("claimed %v with storage off", got)
	}
	if n, _, err := f.s.OwedAudio(t.Context()); err != nil || n != 1 {
		t.Fatalf("owed = %d, %v", n, err)
	}
	// A save that was out when the switch came answers with a refusal. That must not be the last word.
	sent := f.offers()
	f.settle("sync_off", true, keys...)
	if retry := f.slot(); retry == nil || !retry.After(f.now) || len(*sent) != 0 {
		t.Fatalf("the refused save is due at %v, offers %v", retry, *sent)
	}
	for _, on := range []bool{true, false, true, false} {
		set(on)
	}
	later := f.now.Add(time.Hour)
	if overdue, err := f.s.OverdueAudio(t.Context(), later); err != nil || slices.ContainsFunc(overdue, func(a sessionstore.AudioTarget) bool { return a.UID == "owner" }) {
		t.Fatalf("overdue = %+v, %v with storage off", overdue, err)
	}
	set(true)
	if got := claim(later.Add(time.Hour)); !slices.Equal(got, []string{"bss_a", "bss_b"}) {
		t.Fatalf("claimed %v with storage on again", got)
	}
	if got := f.unsaved(); !slices.Equal(got, keys) || !f.owned(keys...) {
		t.Fatalf("unsaved = %v, want %v", got, keys)
	}
	// Once saved, no later switch asks for a second save.
	f.settle("saved", true, keys...)
	set(false)
	set(true)
	if got := f.unsaved(); len(got) != 0 || f.slot() != nil {
		t.Fatalf("unsaved = %v, slot %v after a save", got, f.slot())
	}
}

// With the copies expired there is nothing left to wait for.
func TestARefusedSaveOfExpiredAudioIsFinal(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	keys := f.unsaved()
	f.expire(keys[0])
	f.settle("sync_off", true, keys...)
	if got := f.unsaved(); len(got) != 0 || f.slot() != nil {
		t.Fatalf("unsaved = %v, slot %v", got, f.slot())
	}
}

// An erasure from before pieces were settled as sync_off leaves no state, only a piece without an object.
func TestAPieceErasedWithoutAStateIsNeitherSavedNorOwned(t *testing.T) {
	t.Parallel()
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
