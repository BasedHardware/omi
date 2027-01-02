package sessionstore

import (
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func settlePhone(t *testing.T, f coverFixture, metadata string) {
	t.Helper()
	f.Plans.Clock = clock.System{}
	admitWithMetadata(t, f.Store, "owner", 1000, 40, metadata, &session.AllowanceClaim{Period: thisMonth(), Seconds: 40})
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
}

func TestClosedRecordingIsNeverChargedAgain(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	f.conversation("live", recording(900, span{900, 1100}))
	settlePhone(t, f, iPhoneClip)
	if got := speechOf(t, f.Store, "owner"); got != 0 {
		t.Fatalf("repeat charged %v seconds", got)
	}
	if got := f.one(monthlyReserved); got != 0 {
		t.Fatalf("repeat reserved %v seconds", got)
	}
}

const (
	dueCount   = `SELECT count(*) FROM session_chunks WHERE metadata ? 'speech_due'`
	nextMinute = `UPDATE session_audio_reservations SET seconds=seconds-61 WHERE request_key IN ('claimat:recordings','claimat:speech_due')`
	twoHours   = `UPDATE session_chunks SET settled_at=statement_timestamp()-interval '2 hours' WHERE metadata ? 'speech_due'`
	freshPhone = `{"client_device_id":"ios_0123abcd","fresh":true}`
)

func TestFileBeforeSealKeepsItsReservationUntilProof(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	live := recording(900, span{900, 1100})
	f.conversation("live", with(live, "record_units_landed_seal_at", nil))
	settlePhone(t, f, freshPhone)
	if got := speechOf(t, f.Store, "owner"); got != 0 || f.one(dueCount) != 1 || f.one(monthlyReserved) != 30 {
		t.Fatalf("speech %v, want pending and reserved", got)
	}
	f.conversation("live", live)
	f.DisableRepeatCheck = true
	for range 5 {
		if got := speechOf(t, f.Store, "owner"); got != 0 || f.one(dueCount) != 1 {
			t.Fatalf("limited check changed file: %v", got)
		}
	}
	// Another caller has this minute's lookup and may be about to prove the repeat.
	f.exec(`UPDATE session_chunks SET settled_at=statement_timestamp()-interval '24 hours'`)
	if got := speechOf(t, f.Store, "owner"); got != 0 || f.one(dueCount) != 1 {
		t.Fatalf("a check without a lookup charged %v", got)
	}
	f.exec(nextMinute)
	publishTogether(t, f, 0)
	if f.one(dueCount) != 0 || f.one(monthlyReserved) != 0 || f.one(`SELECT count(*) FROM session_chunks WHERE state='complete' AND result IS NOT NULL AND metadata->>'live_overlap_seconds'='40'`) != 1 {
		t.Fatal("repeat was not dropped exactly once")
	}
	f.conversation("live", with(live, "smart_merge", true))
	if got := speechOf(t, f.Store, "owner"); got != 0 {
		t.Fatalf("replay after merge charged %v", got)
	}
}

func publishTogether(t *testing.T, f coverFixture, want float64) {
	t.Helper()
	var wg sync.WaitGroup
	for range 2 {
		wg.Go(func() {
			all, _, _, err := f.OwnerSpeech(t.Context(), "owner")
			if err != nil || all[thisMonth()] > want {
				t.Errorf("usage %v %v", all, err)
			}
		})
	}
	wg.Wait()
}

func TestUnprovenFilesCountOnceInAdmissionMonth(t *testing.T) {
	t.Parallel()
	for name, row := range map[string]map[string]any{
		"no recording":       nil,
		"not enough overlap": recording(900, span{1000, 1029}),
		"other phone":        with(recording(900, span{900, 1100}), "client_device_id", "ios_ffffffff"),
		"other source":       with(recording(900, span{900, 1100}), "source", "phone"),
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newCoverFixture(t)
			if row != nil {
				f.conversation("live", row)
			}
			settlePhone(t, f, freshPhone)
			if f.one(dueCount) != 1 {
				t.Fatal("not deferred")
			}
			f.exec(twoHours)
			f.Plans.Clock = clock.Fixed{T: time.Now().UTC().AddDate(0, 1, 0)}
			publishTogether(t, f, 30)
			// A lost response before Python advances its cursor reads the same three receipts.
			for range 2 {
				all, fresh, metered, err := f.OwnerSpeech(t.Context(), "owner")
				if err != nil || all[thisMonth()] != 30 || fresh[thisMonth()] != 30 || metered[thisMonth()] != 30 || len(all) != 1 || f.one(dueCount) != 0 || f.one(monthlyReserved) != 30 {
					t.Fatalf("all %v fresh %v metered %v err %v", all, fresh, metered, err)
				}
			}
		})
	}
}

func TestUnprovenSpeechKeepsReservationAfterADay(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.exec(twoHours)
	f.docs.Mark(t, "owner", map[string]any{})
	if got := speechOf(t, f.Store, "owner"); got != 0 || f.one(dueCount) != 1 {
		t.Fatalf("failed proof charged %v", got)
	}
	f.exec(nextMinute)
	f.exec(`UPDATE session_chunks SET settled_at=statement_timestamp()-interval '24 hours'`)
	publishTogether(t, f, 0)
	if got := speechOf(t, f.Store, "owner"); got != 0 || f.one(dueCount) != 1 || f.one(monthlyReserved) != 30 {
		t.Fatalf("inconclusive check changed speech or reservation: %v", got)
	}
	if f.one("SELECT count(*) FROM session_chunks WHERE metadata ? 'live_overlap_seconds'") != 0 {
		t.Fatal("missing proof was recorded as a match")
	}
}

func TestImmediateSettlementStaysCountedOnNewPod(t *testing.T) {
	t.Parallel()
	for name, metadata := range map[string]string{
		"switch off": iPhoneClip,
		"android":    `{"client_device_id":"android_0123abcd"}`,
		"unnamed":    `{"client_device_id":"ios_e3b0c442"}`,
		"undated":    `{"client_device_id":"ios_0123abcd","untrusted_capture":true}`,
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newCoverFixture(t)
			f.DisableRepeatCheck = name == "switch off"
			settlePhone(t, f, metadata)
			f.DisableRepeatCheck = false
			f.conversation("live", recording(900, span{900, 1100}))
			if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(dueCount) != 0 || f.one(monthlyReserved) != 30 {
				t.Fatalf("immediate charge %v", got)
			}
		})
	}
}

func TestDroppedSpeechReleasesHeldAudioInSameRead(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	f.conversation("live", recording(900, span{900, 1100}))
	settlePhone(t, f, iPhoneClip)
	admitWithMetadata(t, f.Store, "owner", 2000, 30, iPhoneClip, &session.AllowanceClaim{Period: thisMonth(), Seconds: 30})
	if chunkSeconds(t, f.Store, "owner", true) != 30 {
		t.Fatal("expected hold")
	}
	if got := speechOf(t, f.Store, "owner"); got != 0 || f.one(othersFreed) != 1 || f.one(monthlyReserved) != 30 {
		t.Fatalf("speech %v, held file not released", got)
	}
}

func TestLastOverdueRepeatReleasesHeldAudioWithoutAnotherSettlement(t *testing.T) {
	f := newCoverFixture(t)
	f.conversation("live", recording(900, span{900, 1100}))
	settlePhone(t, f, iPhoneClip)
	f.exec(twoHours)
	admitWithMetadata(t, f.Store, "owner", 2000, 30, iPhoneClip, &session.AllowanceClaim{Period: thisMonth(), Seconds: 30})
	if chunkSeconds(t, f.Store, "owner", true) != 30 {
		t.Fatal("expected hold")
	}
	if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
		t.Fatal(err)
	}
	if f.one(dueCount) != 0 || f.one(othersFreed) != 1 || f.one(monthlyReserved) != 30 {
		t.Fatal("last repeat did not fund the held file in the same pass")
	}
}

func TestSettlementsShareRecordingReadAcrossStores(t *testing.T) {
	t.Parallel()
	f := heldRepeat(t)
	f.docs.Mark(t, "owner", map[string]any{})
	attempts := 0
	f.observeReleaseFailed = func() { attempts++ }
	other := New(f.pool, f.queue)
	other.Plans = f.Plans
	other.observeReleaseFailed = f.observeReleaseFailed
	f.exec(`UPDATE session_audio_reservations SET seconds=100 WHERE request_key LIKE 'claim:%'`)
	for _, s := range []*Store{f.Store, other, f.Store, other} {
		s.releaseReplayed(t.Context(), "owner", thisMonth())
	}
	if attempts != 1 {
		t.Fatalf("%d failed reads within minute", attempts)
	}
	f.exec(nextMinute)
	other.releaseReplayed(t.Context(), "owner", thisMonth())
	if attempts != 2 {
		t.Fatalf("%d reads after minute", attempts)
	}
}

func TestReplayedVendorSpeechAndRepeatedSettlementShareOneDecision(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	ctx := t.Context()
	admitWithMetadata(t, f.Store, "owner", 1000, 40, freshPhone, &session.AllowanceClaim{Period: thisMonth(), Seconds: 40})
	f.exec("UPDATE session_chunks SET route='modulate'")
	leases, err := f.Claim(ctx, session.Modulate, 1, 7200, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim %v %v", leases, err)
	}
	key, token := leases[0].Chunk.Key, leases[0].Reservation()
	result := session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":30}`)}
	if err := f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		if ok, err := f.Authorize(ctx, a, key, token); err != nil || !ok {
			t.Fatalf("authorize %v %v", ok, err)
		}
		return f.RecordVendorReceipt(ctx, a, key, token, result)
	}); err != nil {
		t.Fatal(err)
	}
	for i := range 2 {
		if changed, err := f.ReplayVendorReceipt(ctx, session.Modulate); err != nil || changed != (i == 0) {
			t.Fatalf("replay %v %v", changed, err)
		}
	}
	if f.one(dueCount) != 1 || speechOf(t, f.Store, "owner") != 0 {
		t.Fatal("saved reply counted before decision")
	}
	f.exec(twoHours)
	f.exec(nextMinute)
	if got := speechOf(t, f.Store, "owner"); got != 30 {
		t.Fatalf("charged %v", got)
	}
	if err := f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		changed, err := f.Settle(ctx, sc.Admitting(), key, token, result)
		if changed {
			t.Fatal("settlement repeated")
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(dueCount) != 0 {
		t.Fatalf("retry charged %v", got)
	}
}
