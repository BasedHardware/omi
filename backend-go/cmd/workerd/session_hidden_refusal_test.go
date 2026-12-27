package main

import (
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

// notice changes the owner's account, and then sends the notice of it.
func (f *handoverFixture) notice(account map[string]any, notice sessionprivacy.Notice) {
	f.t.Helper()
	if _, err := f.db.Raw.Doc("users/owner").Set(f.t.Context(), account); err != nil {
		f.t.Fatal(err)
	}
	notice.UID, notice.Revision = "owner", time.Unix(int64(f.one("SELECT 1234+count(*) FROM session_owner_privacy")), 0)
	if err := f.privacy.Apply(f.t.Context(), notice); err != nil {
		f.t.Fatal(err)
	}
}

// One switch must not erase words for good. An owner who refuses stored audio, for a while or not, loses the copy of
// the sound at once. The words wait for the same term as anybody's, also when the refusal came before they were hidden,
// and are not shown meanwhile. A legal hold keeps both.
func TestNoSettingEndsTheTermEarly(t *testing.T) {
	refused, syncOff := sessionprivacy.Notice{Refused: true, PurgeStaging: true}, sessionprivacy.Notice{PurgeStaging: true}
	for name, tc := range map[string]struct {
		account map[string]any
		notice  sessionprivacy.Notice
	}{
		"cloud sync off":          {map[string]any{"data_protection_level": "enhanced", "private_cloud_sync_enabled": false}, syncOff},
		"cloud sync unknown":      {map[string]any{"data_protection_level": "enhanced", "private_cloud_sync_enabled": nil}, syncOff},
		"E2EE":                    {map[string]any{"data_protection_level": "e2ee"}, refused},
		"E2EE and cloud sync off": {map[string]any{"data_protection_level": "e2ee", "private_cloud_sync_enabled": false}, refused},
		"a change of protection": {map[string]any{"data_protection_level": "standard",
			"migration_status": map[string]any{"target_level": "enhanced"}}, refused},
	} {
		for _, late := range []bool{false, true} {
			if late && tc.notice.Refused {
				continue // Nothing of such an owner is published, so nothing is hidden.
			}
			for until, where := range map[int64]string{140: "surely deleted", 100: "in the clock margin"} {
				t.Run(name+"/"+where+map[bool]string{true: ", hidden after it"}[late], func(t *testing.T) {
					f, world, cleanup := openPhoneFixture(t), &endings{}, &ownerErasure{held: true}
					f.erase(90, until)
					f.send("", 100)
					var copied []string
					if !late {
						f.publish()
						copied = []string{f.text("SELECT chunk_key FROM hidden_speech")}
					}
					f.notice(tc.account, tc.notice)
					f.publish()
					if err := cleanup.run(f); err != nil || f.hidden() != 1 || len(cleanup.removed) != 0 {
						t.Fatalf("under a legal hold: %v, %v are left, removed %v", err, f.hidden(), cleanup.removed)
					}
					cleanup.held = false
					for range 13 {
						f.exec("UPDATE hidden_speech SET sound_due_at=clock_timestamp() WHERE sound_due_at IS NOT NULL")
						if err := cleanup.run(f); err != nil {
							t.Fatal(err)
						}
						f.keep()
						if ended := f.end(world); ended != 0 || f.hidden() != 1 || f.one("SELECT count(*) FROM hidden_speech WHERE object_uri IS NOT NULL") != 0 {
							t.Fatalf("%d ended, %v are left, or the sound stays", ended, f.hidden())
						}
						f.after(oneDay)
					}
					if !slices.Equal(cleanup.removed, copied) {
						t.Fatalf("removed the sound of %v, want %v", cleanup.removed, copied)
					}
					if f.nextLook() != -1 {
						t.Fatal("something is still owed for a sound that is gone")
					}
					f.after(oneDay + 2*time.Hour)
					if ended := f.end(world); ended != 1 || f.hidden() != 0 {
						t.Fatalf("%d ended after the term", ended)
					}
				})
			}
		}
	}
}

// What a change of the protection level left hidden comes back when an operator asks for it after the change.
func TestAChangeOfProtectionLeavesHiddenWords(t *testing.T) {
	f := openPhoneFixture(t)
	f.hide()
	f.notice(map[string]any{"data_protection_level": "standard", "migration_status": map[string]any{"target_level": "enhanced"}},
		sessionprivacy.Notice{Refused: true, PurgeStaging: true})
	f.allow()
	f.erasePurged()
	if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
		t.Fatalf("%d shown during the change, %v hidden", got, f.hidden())
	}
	f.notice(map[string]any{"data_protection_level": "standard"}, sessionprivacy.Notice{})
	f.erasePurged()
	f.show(80, 150)
	f.publish()
	f.wantTexts("A100. B100.")
}
