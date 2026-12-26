package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// syncOff turns the owner's cloud sync off, or on again.
func (f *handoverFixture) syncOff(off bool, second int64) {
	f.t.Helper()
	if err := f.privacy.Apply(f.t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234+second, 0), PurgeStaging: off}); err != nil {
		f.t.Fatal(err)
	}
}

const soundLeft = `SELECT (SELECT count(*) FROM hidden_speech WHERE object_uri IS NOT NULL)+(SELECT count(*) FROM session_chunks WHERE object_uri IS NOT NULL)`

// With cloud sync off an accepted recording still gets its text, and its audio goes. Hidden words follow it: they wait
// and come back as text, and at no point is a copy of their sound made, renewed or left.
func TestCloudSyncOffLeavesNoSoundOfHiddenWords(t *testing.T) {
	for name, tc := range map[string]struct {
		steps []string
		made  int
	}{
		"off before the words are hidden": {[]string{"off", "publish", "purge", "show"}, 0},
		"off after it":                    {[]string{"publish", "off", "purge", "show"}, 1},
		"asked for before the cleanup":    {[]string{"publish", "off", "show"}, 1},
		"asked for, and then off":         {[]string{"publish", "show", "off"}, 1},
		"a copy that is due":              {[]string{"publish", "wait", "off", "look", "purge", "show"}, 1},
		"an old copy that is asked for":   {[]string{"publish", "wait", "off", "show"}, 1},
	} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.editMark(mergedSources) // Surely deleted words would go with their sound.
			f.send("", 100)
			for i, step := range tc.steps {
				switch step {
				case "off":
					f.syncOff(true, int64(i))
				case "publish":
					f.publish()
					f.wantTexts()
				case "purge":
					f.erasePurged()
					if left := f.one(soundLeft); left != 0 || f.hidden() != 1 {
						t.Fatalf("%v files are left, %v hidden", left, f.hidden())
					}
				case "wait":
					f.after(5 * oneDay)
				case "look":
					if renewed, lost := f.keep(); renewed+lost != 0 {
						t.Fatalf("%d renewed, %d lost", renewed, lost)
					}
				case "show":
					f.allow()
					if got := f.show(80, 150); got != 1 {
						t.Fatalf("shown %v", got)
					}
				}
			}
			f.publish()
			f.wantTexts("A100. B100.")
			f.erasePurged()
			if left := f.one(soundLeft); left != 0 || len(f.bucket().made) != tc.made || len(f.bucket().renewed) != 0 {
				t.Fatalf("%v files are left, %d copies made, %d renewed", left, len(f.bucket().made), len(f.bucket().renewed))
			}
		})
	}
}

// Turned on again before the cleanup, the owner keeps the copy that is there.
func TestCloudSyncOnAgainKeepsTheSoundOfHiddenWords(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.send("", 100)
	f.publish()
	f.syncOff(true, 0)
	f.syncOff(false, 1)
	f.erasePurged()
	if renewed, lost := f.keep(); renewed != 1 || lost != 0 || f.nextLook() < 71 {
		t.Fatalf("%d renewed, %d lost, the next look in %v hours", renewed, lost, f.nextLook())
	}
}

// The notice schedules the audio that it finds. The command waits for it, so none is brought back unseen.
func TestTheCommandWaitsForANotice(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.send("", 100)
	f.publish()
	f.allow()
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(t.Context(), "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", "owner"); err != nil {
		t.Fatal(err)
	}
	short, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	got, showErr := f.gpu.store.ShowHidden(short, "owner", 80, 150)
	if err = tx.Rollback(t.Context()); err != nil {
		t.Fatal(err)
	}
	if showErr == nil || f.hidden() != 1 {
		t.Fatalf("%d shown during a notice, %v hidden", got, f.hidden())
	}
}

// refusedMeanwhile has the owner refuse storage after a publication began to hide words.
type refusedMeanwhile struct {
	batchconv.SessionWriter
	refuse func()
}

func (w refusedMeanwhile) DeletedWords(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) (map[session.IdempotencyKey]session.DeletedWords, error) {
	w.refuse()
	return w.SessionWriter.DeletedWords(ctx, a, row, chunks)
}

// An owner who refuses audio in any way gets no new copy of it. While an account waits for its deletion nothing of it is
// hidden, and when its owner takes that back the words are, with their sound if the bucket still has it.
func TestARefusalStopsTheCopyOfHiddenSound(t *testing.T) {
	for name, tc := range map[string]struct {
		refused, off bool
		made, hidden int
	}{"allowed": {made: 1, hidden: 1}, "account to be deleted": {refused: true}, "cloud sync off": {off: true, hidden: 1},
		"E2EE": {refused: true, off: true, hidden: 1}} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.send("", 100)
			writer := refusedMeanwhile{f.writer(), func() {
				if _, err := f.pool.Exec(t.Context(), `INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging)
					VALUES ('owner',now(),0,'',$1,false,$2) ON CONFLICT DO NOTHING`, tc.refused, tc.off); err != nil {
					t.Error(err)
				}
			}}
			for range 4 {
				for _, err := range f.pass(writer) {
					if tc.hidden > 0 || !errors.Is(err, queue.ErrDeferred) {
						t.Fatal(err)
					}
				}
			}
			if made := len(f.bucket().made); made != tc.made || f.hidden() != float64(tc.hidden) {
				t.Fatalf("%d copies made, want %d; %v hidden, want %d", made, tc.made, f.hidden(), tc.hidden)
			}
			if tc.hidden > 0 {
				f.wantTexts()
				return
			}
			f.wantTexts("") // As for any session that was being published when the refusal came.
			f.exec("DELETE FROM session_owner_privacy")
			f.publish()
			f.wantTexts()
			if sound := f.one("SELECT count(*) FROM hidden_speech WHERE object_uri IS NOT NULL"); sound != 1 {
				t.Fatalf("%v pieces have their sound after the deletion was taken back", sound)
			}
			f.allow()
			if got := f.show(80, 150); got != 1 {
				t.Fatalf("%d shown", got)
			}
			f.publish()
			f.wantTexts("A100. B100.")
		})
	}
}
