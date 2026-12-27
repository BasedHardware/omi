package main

import (
	"context"
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Hidden words come back only when their deletion was opened, and what nobody knows is not taken for that.

// Nobody knows whether an operator opened a deletion whose mark is gone. Its words are neither shown nor erased, not even
// when another deletion that hid them is open, and an alert says so before the 30 days are over.
func TestWordsWhoseMarkIsGoneAreNeitherShownNorErased(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{}
	f.hide()
	mark := f.db.Raw.Doc("users/owner/deleted_conversations/gone")
	if _, err := mark.Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	for day := range 30 {
		if ended := f.end(world); ended != 0 || len(world.erased) != 0 || f.hidden() != 1 {
			t.Fatalf("day %d: %d ended, %v hidden", day, ended, f.hidden())
		}
		want := sessionprivacy.WaitReason("")
		if day >= 27 {
			want = sessionprivacy.WaitMarkGone
		}
		if got := f.late(); got != want {
			t.Fatalf("day %d: late for %q, want %q", day, got, want)
		}
		f.after(oneDay + 10*time.Minute)
	}
	stays := func(because string) {
		t.Helper()
		f.after(oneDay + 10*time.Minute)
		if ended, shown := f.end(world), f.show(80, 150); ended != 0 || shown != 0 || len(world.erased) != 0 || f.hidden() != 1 {
			t.Fatalf("%s: %d ended, %d shown", because, ended, shown)
		}
		if got := f.text("SELECT erase_wait_reason FROM hidden_speech"); got != "mark_gone" {
			t.Fatalf("%s: they wait for %s", because, got)
		}
		f.publish()
		f.wantTexts()
	}
	stays("its only mark is gone")
	f.exec("UPDATE hidden_speech SET hidden_by='{gone,other}'")
	f.deleteOther(nil)
	stays("one of two marks is there")
	f.deleteOther(map[string]any{"late_sound_shown_at": time.Now()})
	stays("one of two is open")
	worker := &sessionRuntime{store: f.gpu.store, writer: f.writer(), gpu: f.gpu}
	for _, deletions := range [][]string{{"gone", "other"}, {"other", "gone"}, {}, nil} {
		words := sessionprivacy.HiddenWords{UID: "owner", First: 90, Last: 140, Deletions: deletions}
		if opened, err := worker.hiddenOpened(t.Context(), words); opened || !errors.Is(err, docstore.ErrDeletionMarkGone) {
			t.Fatalf("%v: opened %t: %v", deletions, opened, err)
		}
	}
}

type unreadMarks struct{}

func (unreadMarks) Opened(context.Context, queue.Admitting, string, []string) (bool, error) {
	return false, errBucket
}

// The command does not show them before the end of their term either. No publication could hide them again.
func TestTheCommandLeavesWordsWhoseMarkIsGone(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide()
	f.allow()
	ref := f.db.Raw.Doc("users/owner/deleted_conversations/gone")
	mark, err := ref.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	f.deleteOther(map[string]any{"late_sound_shown_at": time.Now()})
	for _, by := range []string{"{lost}", "{lost,gone}", "{gone,lost}", "{}"} {
		f.exec("UPDATE hidden_speech SET hidden_by='" + by + "'")
		if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
			t.Fatalf("%s: shown %d", by, got)
		}
	}
	f.exec("UPDATE hidden_speech SET hidden_by='{gone,other}'")
	if _, err = ref.Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
		t.Fatalf("shown %d without a mark", got)
	}
	if _, err = ref.Set(t.Context(), mark.Data()); err != nil {
		t.Fatal(err)
	}
	if got, showErr := f.gpu.store.ShowHidden(t.Context(), "owner", 80, 150, unreadMarks{}); !errors.Is(showErr, errBucket) || got != 0 || f.hidden() != 1 {
		t.Fatalf("shown %d, marks not read: %v", got, showErr)
	}
	if got := f.show(80, 150); got != 1 || f.hidden() != 0 {
		t.Fatalf("shown %d with every mark", got)
	}
	f.publish()
	f.wantTexts("A100. B100.")
}

// Words that name no deletion are not erased as if nobody had asked for them.
func TestWordsThatNameNoDeletionAreNeitherShownNorErased(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{}
	f.hide()
	f.exec("UPDATE hidden_speech SET hidden_by='{}'")
	for day := range 30 {
		if ended := f.end(world); ended != 0 || len(world.erased) != 0 || f.hidden() != 1 {
			t.Fatalf("day %d: %d ended, %v hidden", day, ended, f.hidden())
		}
		f.after(oneDay + 10*time.Minute)
	}
	if got := f.late(); got != sessionprivacy.WaitMarkGone {
		t.Fatalf("late for %q", got)
	}
	f.end(world)
	if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
		t.Fatalf("shown %d", got)
	}
}

// Without a fresh list the words stay after their term, a day at a time. A request for their time does not show them
// then. The worker does at its next look, when it finds the deletion open.
func TestWordsThatWaitForTheListComeBackOnlyWhenTheirDeletionIsOpen(t *testing.T) {
	f := openPhoneFixture(t)
	world := &endings{keep: sessionPurger{docs: f.db.Store}.keep}
	f.hide()
	f.after(27 * oneDay)
	if ended := f.end(world); ended != 0 || f.text("SELECT erase_wait_reason FROM hidden_speech") != "no_list" {
		t.Fatalf("%d ended without a list", ended)
	}
	if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
		t.Fatalf("shown %d", got)
	}
	f.allow()
	if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
		t.Fatalf("shown %d before the look", got)
	}
	f.after(oneDay + 61*time.Minute)
	if ended := f.end(world); ended != 0 || f.hidden() != 0 {
		t.Fatalf("%d ended, %v hidden", ended, f.hidden())
	}
	f.publish()
	f.wantTexts("A100. B100.")
}

// deleteOther writes the mark of another deletion of the same time.
func (f *handoverFixture) deleteOther(more map[string]any) {
	f.t.Helper()
	mark := map[string]any{"created_at": time.Unix(95, 0), "started_at": time.Unix(95, 0), "finished_at": time.Unix(120, 0),
		"client_device_id": "ios_01234567", "deleted_at": time.Unix(100000, 0), "client_session_id": nil}
	maps.Copy(mark, more)
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/other").Set(f.t.Context(), mark); err != nil {
		f.t.Fatal(err)
	}
}

// Of several deletions that hid a piece, one that was opened is enough when the marks of all are there: a publication
// hides again what another one took.
func TestOneOpenedDeletionOfSeveralIsEnough(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide()
	f.deleteOther(nil)
	worker := &sessionRuntime{store: f.gpu.store, writer: f.writer(), gpu: f.gpu}
	check := func(want bool) {
		t.Helper()
		for _, deletions := range [][]string{{"gone", "other"}, {"other", "gone"}} {
			words := sessionprivacy.HiddenWords{UID: "owner", First: 90, Last: 140, Deletions: deletions}
			if opened, err := worker.hiddenOpened(t.Context(), words); opened != want || err != nil {
				t.Fatalf("%v: opened %t: %v", deletions, opened, err)
			}
		}
	}
	check(false)
	f.allow()
	check(true)
}

// Only the deletions that hid a piece matter. Another one of that time keeps nothing.
func TestAnotherOpenedDeletionKeepsNothing(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{}
	f.hide()
	f.deleteOther(map[string]any{"late_sound_shown_at": time.Now()})
	f.after(15 * oneDay)
	if ended := f.end(world); ended != 1 || f.hidden() != 0 {
		t.Fatalf("%d ended", ended)
	}
}
