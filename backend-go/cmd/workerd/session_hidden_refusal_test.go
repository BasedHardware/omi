package main

import (
	"maps"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

// notice changes the owner's account, and then sends the notice of it.
func (f *handoverFixture) notice(account map[string]any, notice sessionprivacy.Notice, second int64) {
	f.t.Helper()
	if _, err := f.db.Raw.Doc("users/owner").Set(f.t.Context(), account); err != nil {
		f.t.Fatal(err)
	}
	notice.UID, notice.Revision = "owner", time.Unix(1234+second, 0)
	if err := f.privacy.Apply(f.t.Context(), notice); err != nil {
		f.t.Fatal(err)
	}
}

func (f *handoverFixture) cloudSyncOff(second int64) {
	f.notice(map[string]any{"data_protection_level": "enhanced", "private_cloud_sync_enabled": false}, sessionprivacy.Notice{PurgeStaging: true}, second)
}

func (f *handoverFixture) endToEnd(second int64) {
	f.notice(map[string]any{"data_protection_level": "e2ee"}, sessionprivacy.Notice{Refused: true, PurgeStaging: true}, second)
}

func (f *handoverFixture) protectionChanges(second int64) {
	f.notice(map[string]any{"data_protection_level": "standard", "migration_status": map[string]any{"target_level": "enhanced"}}, sessionprivacy.Notice{Refused: true, PurgeStaging: true}, second)
}

// mergedSources makes a deletion one that may cover the time of another conversation: nothing in it was surely deleted.
var mergedSources = map[string]any{"has_merged_sources": true}

func (f *handoverFixture) editMark(more map[string]any) {
	f.t.Helper()
	ref := f.db.Raw.Doc("users/owner/deleted_conversations/gone")
	doc, err := ref.Get(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	fields := doc.Data()
	maps.Copy(fields, more)
	if _, err = ref.Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// An owner who turned cloud sync off has given up the words of the deleted time twice, and they go at once. Words in
// the clock margin, or in time that may not have been deleted, wait for their term without sound. With E2EE nothing is
// shown to the owner again, and all of them go. A change of the protection level refuses storage for a while, and
// takes no words. A legal hold stops all of it. An owner on the operators' list is erased too: it is the owner who asks.
func TestARefusalErasesWhatWasSurelyDeleted(t *testing.T) {
	for name, tc := range map[string]struct {
		until     int64
		mark      map[string]any
		withSound bool
		left      float64
	}{
		"surely deleted":           {until: 140, withSound: true},
		"surely deleted, no sound": {until: 140},
		"in the clock margin":      {until: 100, withSound: true, left: 1},
		"in the margin, no sound":  {until: 100, left: 1},
		"perhaps in another one's": {until: 140, mark: mergedSources, withSound: true, left: 1},
	} {
		for reason, why := range map[string]struct {
			refuse func(*handoverFixture, int64)
			left   float64
		}{
			"cloud sync off":         {(*handoverFixture).cloudSyncOff, tc.left},
			"E2EE":                   {(*handoverFixture).endToEnd, 0},
			"a change of protection": {(*handoverFixture).protectionChanges, 1},
		} {
			t.Run(name+"/"+reason, func(t *testing.T) {
				f := openPhoneFixture(t)
				f.erase(90, tc.until)
				if tc.mark != nil {
					f.editMark(tc.mark)
				}
				f.bucket().gone = !tc.withSound
				f.send("", 100)
				f.publish()
				copied := f.text("SELECT chunk_key FROM hidden_speech")
				why.refuse(f, 0)
				cleanup := &ownerErasure{held: true}
				if err := cleanup.run(f); err != nil || f.hidden() != 1 || len(cleanup.removed) != 0 {
					t.Fatalf("under a legal hold: %v, %v are left, removed %v", err, f.hidden(), cleanup.removed)
				}
				f.exec("UPDATE hidden_speech SET sound_due_at=clock_timestamp() WHERE sound_due_at IS NOT NULL")
				f.exec("UPDATE session_chunks SET staging_purge_at=clock_timestamp() WHERE staging_purge_at IS NOT NULL")
				cleanup.held = false
				if err := cleanup.run(f); err != nil || f.hidden() != why.left || tc.withSound && !slices.Contains(cleanup.removed, copied) {
					t.Fatalf("%v, %v are left, removed %v", err, f.hidden(), cleanup.removed)
				}
				if f.one("SELECT count(*) FROM hidden_speech WHERE object_uri IS NOT NULL OR sound_due_at IS NOT NULL") != 0 {
					t.Fatal("the sound stays")
				}
				if ages, err := f.privacy.Backlog(t.Context()); err != nil || sessionprivacy.AgesOf(ages).Oldest() != 0 {
					t.Fatalf("something still waits: %v %v", ages, err)
				}
			})
		}
	}
}

// The words that a change of protection left come back after it, and E2EE as its result erases them.
func TestAChangeOfProtectionLeavesHiddenWords(t *testing.T) {
	for name, finish := range map[string]func(*handoverFixture){
		"the usual end": func(f *handoverFixture) {
			f.notice(map[string]any{"data_protection_level": "standard"}, sessionprivacy.Notice{}, 1)
		},
		"E2EE": func(f *handoverFixture) { f.endToEnd(1) },
	} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.hide(140)
			f.protectionChanges(0)
			f.allow()
			f.erasePurged()
			if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
				t.Fatalf("%d shown during the change, %v hidden", got, f.hidden())
			}
			finish(f)
			f.erasePurged()
			f.show(80, 150)
			f.publish()
			if f.hidden() != 0 {
				t.Fatalf("%v hidden", f.hidden())
			}
			if name == "E2EE" {
				f.wantTexts()
			} else {
				f.wantTexts("A100. B100.")
			}
		})
	}
}

// An accepted upload is still published with cloud sync off. What a deletion hides from it then goes too, if it was
// surely deleted.
func TestWordsHiddenAfterCloudSyncWasTurnedOff(t *testing.T) {
	for name, tc := range map[string]struct {
		until int64
		left  float64
	}{"surely deleted": {140, 0}, "in the clock margin": {100, 1}} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, tc.until)
			f.send("", 100)
			f.cloudSyncOff(0)
			f.publish()
			if f.hidden() != 1 || len(f.bucket().made) != 0 {
				t.Fatalf("%v hidden, %d copies", f.hidden(), len(f.bucket().made))
			}
			f.erasePurged()
			if f.hidden() != tc.left {
				t.Fatalf("%v are left, want %v", f.hidden(), tc.left)
			}
		})
	}
}

// Of an account that is being deleted the sound goes. Its words go with the account, or stay when it is kept after all.
func TestARefusalOfADeletingAccountTakesTheSound(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide(140)
	if _, err := f.db.Raw.Doc("account_deletions/owner").Set(t.Context(), map[string]any{"wipe_status": "pending_deletion"}); err != nil {
		t.Fatal(err)
	}
	f.endToEnd(0)
	f.erasePurged()
	if f.hidden() != 1 || f.one("SELECT count(*) FROM hidden_speech WHERE object_uri IS NOT NULL") != 0 {
		t.Fatalf("%v hidden, and the sound is there", f.hidden())
	}
}

// A refusal that ends before the cleanup came leaves the words as they were.
func TestARefusalThatEndedErasesNothing(t *testing.T) {
	f := openPhoneFixture(t)
	f.bucket().gone = true
	f.hide(140)
	for revision, refused := range []bool{true, false} {
		if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234+int64(revision), 0), Refused: refused, PurgeStaging: refused}); err != nil {
			t.Fatal(err)
		}
	}
	if err := new(ownerErasure).run(f); err != nil || f.hidden() != 1 || f.nextLook() != -1 {
		t.Fatalf("%v, %v are left, the next look is in %v hours", err, f.hidden(), f.nextLook())
	}
}

// A change of protection that ends with cloud sync off leaves the words that were not surely deleted, and nothing of them is owed.
func TestCloudSyncOffAfterAChangeOfProtection(t *testing.T) {
	for until, left := range map[int64]float64{140: 0, 100: 1} {
		f := openPhoneFixture(t)
		f.bucket().gone = true
		f.hide(until)
		f.protectionChanges(0)
		f.cloudSyncOff(1)
		if err := new(ownerErasure).run(f); err != nil || f.hidden() != left || f.nextLook() != -1 {
			t.Fatalf("deleted until %d: %v, %v are left, the next look is in %v hours", until, err, f.hidden(), f.nextLook())
		}
	}
}
