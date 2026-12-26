package sessionstore

import (
	"crypto/sha256"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const oldCopies = `UPDATE session_chunks SET object_generation=(extract(epoch FROM clock_timestamp()-interval '40 days')*1000000)::bigint`

// No schedule brings back older audio. A call that asks for it does, for its one owner.
func TestOlderAudioWaitsForACallThatAsks(t *testing.T) {
	for name, reopen := range reopenCases {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			reopen(f)
			f.automatic = true
			if got := f.release("review", fullCover, false); got != (PaidRelease{State: "none", Closed: 1}) {
				t.Fatalf("review = %+v", got)
			}
			if owners := f.due(); len(owners) != 0 {
				t.Fatalf("due = %v", owners)
			}
			f.automatic = false
			for _, dryRun := range []bool{true, false} {
				if got := f.release("asked", fullCover, dryRun); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}) {
					t.Fatalf("asked, dry run %t = %+v", dryRun, got)
				}
			}
		})
	}
}

// A recording that was never sealed may still get its words, so its older file stays closed as it is.
func TestOlderAudioThatAnUnsealedConversationStoresStaysClosed(t *testing.T) {
	unsealed := func(held ...span) map[string]any {
		c := recording(900, held...)
		for _, key := range []string{"record_sealed_at", "record_units_landed_seal_at", "record_audio_closed"} {
			delete(c, key)
		}
		return c
	}
	all := unsealed(span{900, 1100})
	closed, open := PaidRelease{State: "none", Unsealed: 1}, PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}
	aside := PaidRelease{State: "none", Recorded: 1, RecordedSeconds: 40}
	for name, tc := range map[string]struct {
		conversations []map[string]any
		want          PaidRelease
	}{
		"unsealed":                      {[]map[string]any{all}, closed},
		"sealed with its words":         {[]map[string]any{recording(900, span{900, 1100})}, aside},
		"half unsealed":                 {[]map[string]any{recording(900, span{900, 1015}), unsealed(span{1015, 1100})}, closed},
		"unsealed, more than ten new":   {[]map[string]any{unsealed(span{900, 1029})}, open},
		"unsealed, of another phone":    {[]map[string]any{with(all, "client_device_id", "ios_99999999")}, open},
		"unsealed, discarded":           {[]map[string]any{with(all, "discarded", true)}, open},
		"unsealed, failed":              {[]map[string]any{with(all, "status", "failed")}, open},
		"unsealed, deleted":             {[]map[string]any{with(with(all, "deleted", true), "discarded", true)}, closed},
		"unsealed, joined with another": {[]map[string]any{with(all, "sync_merged_from", []any{"donor"})}, open},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			for i, c := range tc.conversations {
				f.conversation(string(rune('a'+i)), c)
			}
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			reopenCases["an epoch Go continued"](f)
			for _, dryRun := range []bool{true, false} {
				if got := f.release("one", fullCover, dryRun); got != tc.want {
					t.Fatalf("release, dry run %t = %+v, want %+v", dryRun, got, tc.want)
				}
			}
			if tc.want != closed {
				return
			}
			if kept := f.one(`SELECT count(*) FROM session_chunks WHERE state='failed' AND object_uri IS NOT NULL AND NOT metadata ? 'already_recorded'`); kept != 1 {
				t.Fatal("the file is not as it was")
			}
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"already_recorded":0}'`)
			if got := f.release("given back", fullCover, false); got != open {
				t.Fatalf("given back = %+v", got)
			}
		})
	}
	t.Run("sealed later", func(t *testing.T) {
		f := newCoverFixture(t)
		f.conversation("c", all)
		admitRecording(t, f.Store, "owner", 1000, 40)
		f.expire("owner")
		reopenCases["an old copy under a hold"](f)
		if got := f.release("before", fullCover, false); got != closed {
			t.Fatalf("before = %+v", got)
		}
		f.conversation("c", recording(900, span{900, 1100}))
		if got := f.release("after", fullCover, false); got != aside {
			t.Fatalf("after = %+v", got)
		}
	})
	t.Run("recent audio of Go's own epoch", func(t *testing.T) {
		f := newCoverFixture(t)
		f.conversation("c", all)
		admitRecording(t, f.Store, "owner", 1000, 40)
		f.expire("owner")
		f.automatic = true
		if got := f.release("review", fullCover, false); got != open {
			t.Fatalf("review = %+v", got)
		}
	})
}

// Epoch 2 has no receipt, so Python may have had it. Ordinary work left in epoch 3 does not change that.
func TestUnfinishedWorkDoesNotOpenAnOldCopyWithoutReceipts(t *testing.T) {
	for name, old := range map[string]bool{"old": true, "recent": false} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.bucket.held = true
			if old {
				f.exec(oldCopies)
			}
			f.exec(`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',3);` + goReceipt(4, true))
			f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,kind,state,capture_start_s,capture_end_s,metadata)
				SELECT uid,'working',session_id,'external_upload','pending',5000,5040,metadata||'{"engine_epoch":3}' FROM session_chunks`)
			if got := f.release("without", fullCover, true); got.Reopened == 0 != old || got.Unproven == 1 != old || got.AfterDeletion != 0 {
				t.Fatalf("without receipts, dry run = %+v", got)
			}
			if got := f.release("without", fullCover, false); got.Reopened == 0 != old || got.Unproven != 0 {
				t.Fatalf("without receipts = %+v", got)
			}
			if !old {
				return
			}
			f.exec(goReceipt(2, true) + ";" + goReceipt(3, true))
			if got := f.release("with", fullCover, true); got.Reopened != 1 || got.Unproven != 0 {
				t.Fatalf("with receipts = %+v", got)
			}
		})
	}
}

// The deletion of a recording that Go did not make stores no time.
func TestOlderAudioStaysClosedAfterADeletionOfUnknownTime(t *testing.T) {
	const deleted = `INSERT INTO session_privacy_purges(uid,conversation_id,enqueued_at,fenced_at,finished_at) VALUES ('owner',$1,to_timestamp($2::float8),now(),now())`
	for name, tc := range map[string]struct {
		device, conversation string
		at                   float64
		open                 bool
	}{
		"exact start":                    {iPhone, "gone", 1000, false},
		"an Android file":                {"android_0123abcd", "gone", 1100, false},
		"an unknown phone's":             {"", "gone", 1100, false},
		"recorded after the deletion":    {"android_0123abcd", "gone", 999, true},
		"one chunk of a recording by Go": {"android_0123abcd", "chunk/ab", 1100, true},
		"an iPhone's":                    {iPhone, "gone", 1100, false},
		"an iPhone's, recorded after it": {iPhone, "gone", 999, true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.exec(`UPDATE session_chunks SET metadata=metadata||jsonb_build_object('client_device_id',$1::text)`, tc.device)
			reopenCases["an epoch Go continued"](f)
			f.exec(deleted, tc.conversation, tc.at)
			if got := f.release("one", fullCover, true); got.Reopened == 1 != tc.open || got.Unproven == 0 != tc.open || got.AfterDeletion != got.Unproven {
				t.Fatalf("release = %+v", got)
			}
		})
	}
}

// The file of a deleted recording stays closed whatever is left of that recording's row.
func TestOlderAudioOfADeletedIPhoneRecordingStaysClosed(t *testing.T) {
	gone := with(recording(900, span{900, 1100}), "deleted", true)
	for name, row := range map[string]map[string]any{
		"row lists its audio":    gone,
		"audio list emptied":     with(gone, "audio_files", []any{}),
		"units not all landed":   with(gone, "record_units_landed_seal_at", nil),
		"audio partial":          with(gone, "record_audio_partial", true),
		"merged from another":    with(gone, "sync_merged_from", []any{"donor"}),
		"row removed altogether": nil,
	} {
		for reopened, reopen := range reopenCases {
			t.Run(name+"/"+reopened, func(t *testing.T) {
				f := newCoverFixture(t)
				if row != nil {
					f.conversation("c", row)
				}
				admitRecording(t, f.Store, "owner", 1000, 40)
				f.expire("owner")
				reopen(f)
				f.exec(`INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at) VALUES ('owner','c',now(),now())`)
				if got := f.release("dry", fullCover, true); got.Chunks != 0 || got.Unproven != 1 || got.AfterDeletion != 1 {
					t.Fatalf("dry run = %+v", got)
				}
				if got := f.release("one", fullCover, false); got != (PaidRelease{State: "none"}) {
					t.Fatalf("release = %+v", got)
				}
				if n := f.transcribe(5); n != 0 {
					t.Fatalf("transcribed %d", n)
				}
			})
		}
	}
}

// Only a deleted recording that Go made has its whole time, so only that one leaves other audio open.
func TestADeletedRecordingOfGoClosesItsOwnTimeOnly(t *testing.T) {
	made := session.Key("owner", 900, sha256.Sum256([]byte("clip"))).SessionID()
	for id, open := range map[string]bool{made: true, session.SuccessorID(made): true, "live": false, "bssx0123": false} {
		t.Run(id, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			admitRecording(t, f.Store, "owner", 4000, 40)
			f.expireThrough("owner", 4000)
			reopenCases["an old copy under a hold"](f)
			f.exec(`INSERT INTO session_privacy_purges(uid,conversation_id,capture_start_s,capture_end_s,fenced_at,finished_at) VALUES ('owner',$1,900,940,now(),now())`, id)
			if got := f.release("dry", fullCover, true); got.AfterDeletion != got.Unproven || got.Unproven == 0 != open {
				t.Fatalf("dry run = %+v", got)
			}
			if got := f.release("one", fullCover, false); got.Reopened == 1 != open {
				t.Fatalf("release = %+v", got)
			}
			if near := f.one(`SELECT count(*) FROM session_chunks WHERE capture_start_s=1000 AND state='failed'`); near != 1 {
				t.Fatal("audio within the deleted time came back")
			}
		})
	}
}
