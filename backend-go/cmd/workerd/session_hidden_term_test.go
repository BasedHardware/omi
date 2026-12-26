package main

import (
	"context"
	"errors"
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// Words that a deletion hid wait for their owner to ask for them. These tests end the wait.

// endings are the outside effects of the end of a wait: the sound it erased, and what stops it.
type endings struct {
	erased  []string
	held    bool
	keep    func(context.Context, string) (bool, error) // Nobody is kept without it.
	storage error
	during  func() // Runs once, after a row was found and before it is erased.
}

func (f *handoverFixture) eraser(e *endings) sessionprivacy.Eraser {
	worker := &sessionRuntime{store: f.gpu.store, writer: f.writer(), gpu: f.gpu}
	return sessionprivacy.Eraser{
		Show: worker.showHidden,
		Opened: func(ctx context.Context, words sessionprivacy.HiddenWords) (bool, error) {
			opened, err := worker.hiddenOpened(ctx, words)
			if during := e.during; during != nil {
				e.during = nil
				during()
			}
			return opened, err
		},
		Begin: func(ctx context.Context, uid string) (bool, func(context.Context) error, error) {
			_, release, err := noHold(ctx, uid)
			return e.held, release, err
		},
		Keep: func(ctx context.Context, uid string) (bool, error) {
			if e.keep == nil {
				return false, nil
			}
			return e.keep(ctx, uid)
		},
		Remove: func(_ context.Context, _, key string) error {
			if e.storage == nil {
				e.erased = append(e.erased, key)
			}
			return e.storage
		},
	}
}

// end is one look of the worker for waits that are over.
func (f *handoverFixture) end(e *endings) int {
	f.t.Helper()
	ended, err := f.privacy.EndHidden(f.t.Context(), f.eraser(e))
	if !errors.Is(err, e.storage) {
		f.t.Fatal(err)
	}
	return ended
}

// hide has the owner's sound of 100 hidden by a deletion that ends at until.
func (f *handoverFixture) hide(until int64) {
	f.t.Helper()
	f.erase(90, until)
	f.send("", 100)
	f.publish()
	if f.hidden() != 1 {
		f.t.Fatalf("%v rows are hidden", f.hidden())
	}
}

// Nothing goes before the term is over. Then the hidden words and their sound are erased, and nothing else: not the
// shown words of the same piece, not its neighbour, not the conversation.
func TestHiddenWordsAreErasedWhenTheirTermIsOver(t *testing.T) {
	for name, tc := range map[string]struct {
		until int64
		shown []string
	}{
		"wholly hidden": {140, []string{"A400. B400."}},
		"partly hidden": {100, []string{"A400. B400.", "B100."}},
	} {
		t.Run(name, func(t *testing.T) {
			f, world := openPhoneFixture(t), &endings{}
			f.erase(90, tc.until)
			f.send("", 100, 400)
			f.publish()
			f.wantTexts(tc.shown...)
			copied := f.text("SELECT chunk_key FROM hidden_speech")
			f.after(14*oneDay + 30*time.Minute)
			if ended := f.end(world); ended != 0 || f.hidden() != 1 {
				t.Fatalf("%d ended in time to be asked for", ended)
			}
			f.after(time.Hour)
			if ended := f.end(world); ended != 1 || f.hidden() != 0 || !slices.Equal(world.erased, []string{copied}) {
				t.Fatalf("%d ended, %v are left, erased the sound of %v", ended, f.hidden(), world.erased)
			}
			f.allow()
			if got := f.show(80, 150); got != 0 {
				t.Fatalf("shown %d", got)
			}
			// More sound of the session makes the conversation again.
			f.send("", 412)
			f.publish()
			f.wantTexts(append([]string{"A400. B400. A412. B412."}, tc.shown[1:]...)...)
		})
	}
}

// A command that opened the deletions in the last minute of the term asks workerd too late. The worker then shows the
// words, and they stay for good.
func TestWordsAskedForAtTheEndOfTheirTermStay(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{}
	f.hide(140)
	f.after(14*oneDay + 30*time.Minute)
	f.allow()
	if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
		t.Fatalf("shown %d, %v hidden", got, f.hidden())
	}
	for range 3 {
		f.after(31 * time.Minute)
		if ended := f.end(world); ended != 0 || len(world.erased) != 0 {
			t.Fatalf("%d ended", ended)
		}
		f.publish()
		f.wantTexts("A100. B100.")
	}
}

// The operator's command opens the deletion first and then asks workerd for the words. If the second half never came,
// or found cloud sync off, the end of the term does it: the person has asked for these words. A mark that is gone
// hides nothing any more.
func TestWordsWhoseDeletionWasOpenedAreShownAndNotErased(t *testing.T) {
	for _, name := range []string{"the command stopped half way", "cloud sync was off", "the mark is gone"} {
		t.Run(name, func(t *testing.T) {
			f, world := openPhoneFixture(t), &endings{}
			off := name == "cloud sync was off"
			sync := func(revision int64, off bool) {
				if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(revision, 0), Refused: off}); err != nil {
					t.Fatal(err)
				}
			}
			f.hide(140)
			f.after(10 * oneDay)
			f.allow()
			if name == "the mark is gone" {
				if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/gone").Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
			}
			if off {
				sync(1234, true)
				if got := f.show(80, 150); got != 0 {
					t.Fatalf("shown %d", got)
				}
			}
			for day := range 30 {
				f.after(oneDay + 10*time.Minute)
				if ended := f.end(world); ended != 0 || len(world.erased) != 0 {
					t.Fatalf("day %d: %d ended", day, ended)
				}
				if !off && day == 4 && f.hidden() != 0 {
					t.Fatal("still hidden")
				}
			}
			if off {
				sync(1235, false)
				f.after(oneDay + 10*time.Minute)
				f.end(world)
			}
			f.publish()
			f.wantTexts("A100. B100.")
		})
	}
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

// Of several deletions that hid a piece, one that was opened is enough.
func TestOneOpenedDeletionOfSeveralIsEnough(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide(140)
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
	f.hide(140)
	f.deleteOther(map[string]any{"late_sound_shown_at": time.Now()})
	f.after(15 * oneDay)
	if ended := f.end(world); ended != 1 || f.hidden() != 0 {
		t.Fatalf("%d ended", ended)
	}
}

// What changes after a row was found counts: words that another worker shows, an owner's erasure that runs, or the
// owner's own deletion.
func TestTheEndLooksAgainBeforeItErases(t *testing.T) {
	for name, change := range map[string]func(*handoverFixture) (end func()){
		"another worker": func(f *handoverFixture) func() {
			f.allow()
			f.exec("UPDATE hidden_speech SET hidden_until=clock_timestamp()+interval '1 day'")
			if got := f.show(80, 150); got != 1 {
				f.t.Fatalf("shown %d", got)
			}
			return func() {}
		},
		"an erasure of the owner": func(f *handoverFixture) func() {
			tx, err := f.pool.Begin(f.t.Context())
			if err != nil {
				f.t.Fatal(err)
			}
			if _, err = tx.Exec(f.t.Context(), "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", "owner"); err != nil {
				f.t.Fatal(err)
			}
			return func() {
				if err := tx.Rollback(f.t.Context()); err != nil {
					f.t.Error(err)
				}
			}
		},
		"the owner's deletion": func(f *handoverFixture) func() {
			f.exec("UPDATE hidden_speech SET erase_asked_at=now(),erase_due_at=now()")
			return func() {}
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.hide(140)
			f.after(15 * oneDay)
			after := func() {}
			world := &endings{during: func() { after = change(f) }}
			ended := f.end(world)
			after()
			if ended != 0 || len(world.erased) != 0 {
				t.Fatalf("%d ended, erased the sound of %v", ended, world.erased)
			}
		})
	}
}

// A command can show words after they were found, and another deletion can hide them again. Nothing that stops the end
// of the old term may shorten the new one.
func TestATermThatBeganAgainIsNotShortened(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide(140)
	f.after(15 * oneDay)
	world := &endings{
		during: func() { f.exec("UPDATE hidden_speech SET hidden_until=now()+interval '14 days'") },
		keep:   func(context.Context, string) (bool, error) { return true, nil },
	}
	f.end(world)
	if left := f.one("SELECT extract(epoch FROM hidden_until-now())/86400 FROM hidden_speech"); left < 13.9 {
		t.Fatalf("the new term ends in %v days", left)
	}
}

// The worker's own step shows words whose deletion was opened, and an account that is being erased is no failure.
func TestTheWorkerShowsOpenedWordsAndLeavesAnErasedOwner(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide(140)
	f.after(15 * oneDay)
	f.allow()
	steps := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "steps"}, []string{"phase", "outcome"})
	worker := &sessionRuntime{store: f.gpu.store, privacy: f.privacy, writer: f.writer(), gpu: f.gpu, steps: steps}
	if err := worker.keepHiddenSound(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.publish()
	f.wantTexts("A100. B100.")
	if err := f.gpu.queue.EraseQueue(t.Context(), "owner"); err != nil {
		t.Fatal(err)
	}
	words := sessionprivacy.HiddenWords{UID: "owner", First: 90, Last: 140, Deletions: []string{"gone"}}
	if opened, err := worker.hiddenOpened(t.Context(), words); opened || !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("opened %t: %v", opened, err)
	}
}

// Under a legal hold nothing goes, not even the sound by the bucket's rule. It ends when the hold does.
func TestALegalHoldKeepsHiddenWordsAndTheirSound(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{held: true}
	f.hide(140)
	for day := range 30 {
		f.keep()
		if ended := f.end(world); ended != 0 {
			t.Fatalf("day %d: %d ended", day, ended)
		}
		if age := f.one(oldestCopy); age >= 5 {
			t.Fatalf("day %d: a copy is %v days old", day, age)
		}
		f.after(oneDay + 10*time.Minute)
	}
	if f.hidden() != 1 {
		t.Fatal("held words are gone")
	}
	world.held = false
	f.after(oneDay)
	if ended := f.end(world); ended != 1 || f.hidden() != 0 {
		t.Fatalf("%d ended after the hold", ended)
	}
}

// A worker without this step stops renewing the sound at the end of the term. While the words stay, so does their sound.
func TestSoundOfWordsThatStayIsRenewedAgain(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{held: true}
	f.hide(140)
	f.after(15 * oneDay)
	f.exec("UPDATE hidden_speech SET sound_due_at=NULL")
	if ended := f.end(world); ended != 0 || f.one("SELECT count(*) FROM hidden_speech WHERE sound_due_at<=clock_timestamp()") != 1 {
		t.Fatalf("%d ended, and nobody renews the sound", ended)
	}
}

// No timer erases an owner on the operators' list. Without a list that was sent lately it erases nobody, and says so.
func TestTheListKeepsHiddenWordsAndTheirSound(t *testing.T) {
	f := openPhoneFixture(t)
	world := &endings{keep: sessionPurger{docs: f.db.Store}.keep}
	put := func(id string, fields map[string]any) {
		if _, err := f.db.Raw.Doc("timed_erasure_keeps/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	f.hide(140)
	wait := func(days int) (warned int) {
		t.Helper()
		for day := range days {
			f.keep()
			ended, err := f.privacy.EndHidden(t.Context(), f.eraser(world))
			if errors.Is(err, docstore.ErrNoTimedErasureList) {
				warned++
			} else if err != nil {
				t.Fatal(err)
			}
			if age := f.one(oldestCopy); ended != 0 || age >= 5 {
				t.Fatalf("day %d: %d ended, a copy is %v days old", day, ended, age)
			}
			f.after(oneDay + 10*time.Minute)
		}
		return warned
	}
	if warned := wait(30); warned < 7 {
		t.Fatalf("warned %d times about the list", warned)
	}
	put("owner", map[string]any{"listed_at": time.Now()})
	put("_sent", map[string]any{"sent_at": time.Now()})
	if warned := wait(14); warned != 0 {
		t.Fatalf("warned %d times with a fresh list", warned)
	}
	if len(world.erased) != 0 || f.hidden() != 1 {
		t.Fatal("kept words are gone")
	}
	if _, err := f.db.Raw.Doc("timed_erasure_keeps/owner").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if ended := f.end(world); ended != 1 || f.hidden() != 0 {
		t.Fatalf("%d ended when the owner had left the list", ended)
	}
}

// Words go only together with their sound. A failed delete is repeated after an hour, and stops no other row.
func TestHiddenWordsWaitForTheirSoundToBeErased(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{storage: errors.New("synthetic storage failure")}
	f.erase(90, 140)
	f.send("", 100, 115)
	f.publish()
	f.after(15 * oneDay)
	if ended := f.end(world); ended != 0 || f.hidden() != 2 {
		t.Fatalf("%d ended without their sound", ended)
	}
	world.storage = nil
	if ended := f.end(world); ended != 0 {
		t.Fatal("not backed off")
	}
	f.after(61 * time.Minute)
	if ended := f.end(world); ended != 2 || f.hidden() != 0 {
		t.Fatalf("%d ended", ended)
	}
}

// Two uploads of one session were hidden at different times. Each has its own term.
func TestEachHiddenPieceHasItsOwnTerm(t *testing.T) {
	f, world := openPhoneFixture(t), &endings{}
	f.hide(140)
	f.after(10 * oneDay)
	f.send("", 115)
	f.publish()
	f.after(5 * oneDay)
	if ended := f.end(world); ended != 1 || f.one("SELECT capture_start_s FROM hidden_speech") != 115 {
		t.Fatalf("%d ended", ended)
	}
	f.after(10 * oneDay)
	if ended := f.end(world); ended != 1 || len(world.erased) != 2 || world.erased[0] == world.erased[1] {
		t.Fatalf("%d ended, erased %v", ended, world.erased)
	}
}
