package sessionstore

import (
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func publishMinutes(t *testing.T, f coverFixture, n int) (s float64) {
	t.Helper()
	for range n {
		s = speechOf(t, f.Store, "owner")
		f.exec(nextMinute)
	}
	return s
}

// n files on n separate days, each day with c unrelated conversations. No match anywhere.
func TestDueScanModerateDays(t *testing.T) {
	for _, tc := range []struct{ files, convs int }{{10, 85}, {40, 22}, {3, 270}} {
		t.Run(fmt.Sprintf("%dx%d", tc.files, tc.convs), func(t *testing.T) {
			f := newCoverFixture(t)
			f.Plans.Clock = clock.System{}
			for i := range tc.files {
				at := 1e6 + float64(i)*10*86400
				f.crowd(at-3600, tc.convs)
				dueAt(t, f, at)
			}
			f.exec(twoHours)
			s := publishMinutes(t, f, 5)
			if s != float64(tc.files*30) || f.one(dueCount) != 0 || f.one(monthlyReserved) != s {
				t.Fatalf("speech %v due %v", s, f.one(dueCount))
			}
		})
	}
}

// Five half-days used to merge into one window. Only the first two lookbacks contain the crowd.
func TestDueScanMergedDays(t *testing.T) {
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	f.crowd(1e6-3600, recordedReads+5)
	for i := range 5 {
		dueAt(t, f, 1e6+float64(i)*43200)
	}
	f.exec(twoHours)
	s := publishMinutes(t, f, 5)
	if s != 90 || f.one(dueCount) != 2 {
		t.Fatalf("speech %v due %v", s, f.one(dueCount))
	}
	// A new file in grace that a landed recording proves is a repeat, months away.
	f.conversation("proof", recording(9e6-100, span{9e6 - 100, 9e6 + 100}))
	dueAt(t, f, 9e6)
	s = publishMinutes(t, f, 5)
	if s != 90 || f.one(dueCount) != 2 || f.one(monthlyReserved) != 150 {
		t.Fatalf("speech %v due %v reserved %v", s, f.one(dueCount), f.one(monthlyReserved))
	}
}

func TestDueScanInconclusiveShapes(t *testing.T) {
	full := recording(900, span{900, 1100})
	bare := map[string]any{"started_at": moment(900), "source": "omi", "client_device_id": iPhone, "has_content": true, "status": "in_progress", "recording": true, "record_lane_owner": "batch_live_v1"}
	mergedNoSeal := map[string]any{"started_at": moment(900), "finished_at": moment(1100), "source": "omi", "client_device_id": iPhone, "has_content": true, "smart_merge": map[string]any{"role": "survivor"}, "audio_files": full["audio_files"]}
	stale := with(with(with(full, "record_audio_closed", false), "record_upload_sessions", map[string]any{"s": 1}), "finished_at", moment(950))
	for name, c := range map[string]map[string]any{
		"stale seal while recording":                with(full, "status", "in_progress"),
		"live lane row before first upload session": bare,
		"open recording with stale finished_at":     stale,
		"merged survivor without seal fields":       mergedNoSeal,
		"silent recording awaiting proof":           with(with(full, "has_content", false), "record_transcription_empty", map[string]any{"version": 1}),
		"control: open recording no finished_at":    with(full, "record_audio_closed", false),
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("live", c)
			settlePhone(t, f, freshPhone)
			f.exec(twoHours)
			before := publishMinutes(t, f, 2)
			due := f.one(dueCount)
			f.conversation("live", full)
			after := publishMinutes(t, f, 2)
			if before != 0 || due != 1 || after != 0 || f.one(monthlyReserved) != 0 || f.one(dueCount) != 0 {
				t.Fatalf("speech before %v due %v speech after %v reserved %v", before, due, after, f.one(monthlyReserved))
			}
		})
	}
}

// Failed uploads and partial finishes keep record_audio_closed false even
// after the conversation ends. A partial finish carries a marker object.
func endedWithGap(card map[string]any, failed bool) map[string]any {
	card = with(with(card, "status", "completed"), "record_audio_closed", false)
	if failed {
		return with(card, "record_upload_failed", true)
	}
	return with(card, "record_audio_partial", map[string]any{"applied_at": 1})
}

// A publication, then a settlement-driven release, every minute.
func TestDueScanLeavesTurnsForHeldAudio(t *testing.T) {
	for _, stuck := range []string{"none", "upload", "open", "failed", "partial", "batch_sync_v1", "legacy_final_pass_v1"} {
		f := newCoverFixture(t)
		f.Plans.Clock = clock.System{}
		card := with(with(recording(900, span{900, 1100}), "finished_at", moment(1100)), "recording", true)
		heldStart := 5000.0
		switch stuck {
		case "batch_sync_v1", "legacy_final_pass_v1":
			f.conversation("saved", with(savedUploadCard(1000, 1040), "record_lane_owner", stuck))
		case "upload":
			f.conversation("saved", with(savedUploadCard(1000, 1040), "recording", true))
		case "open":
			heldStart = 7e6 // An open recording has no reliable end.
			f.conversation("live", with(card, "record_audio_closed", false))
		case "failed":
			f.conversation("live", endedWithGap(card, true))
		case "partial":
			f.conversation("live", endedWithGap(card, false))
		}
		dueAt(t, f, 1000)
		f.exec(twoHours)
		admitWithMetadata(t, f.Store, "owner", heldStart, 30, iPhoneClip, &session.AllowanceClaim{Period: thisMonth(), Seconds: 1})
		held := f.one("SELECT count(*) FROM session_chunks WHERE ready_at='infinity'")
		f.exec("UPDATE session_audio_reservations SET seconds=100000 WHERE request_key LIKE 'claim:%'")
		for range 5 {
			speechOf(t, f.Store, "owner")
			if err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				f.releaseSettled(t.Context(), sc.Admitting(), thisMonth())
				return nil
			}); err != nil {
				t.Fatal(err)
			}
			f.exec(nextMinute)
		}
		wantDue := 0.0
		if stuck == "open" || stuck == "failed" || stuck == "partial" {
			wantDue = 1
		}
		if f.one(dueCount) != wantDue || held != 1 || f.one("SELECT count(*) FROM session_chunks WHERE ready_at='infinity'") != 0 {
			t.Fatalf("held audio did not advance, overdue stuck %v", stuck)
		}
	}
}

func savedUploadCard(start, end float64) map[string]any {
	return map[string]any{"started_at": moment(start), "finished_at": moment(end), "source": "omi", "client_device_id": iPhone,
		"has_content": true, "status": "completed", "recording": false, "sync_batch_session_id": "saved",
		"audio_files": []any{map[string]any{"id": "a", "chunk_timestamps": []any{start}, "duration": end - start}}}
}

func TestDueScanIgnoresSavedUploadsAndEndedFailures(t *testing.T) {
	earlier := with(recording(1000, span{1000, 2000}), "finished_at", moment(2000))
	v3 := with(with(earlier, "status", "completed"), "recording", true)
	legacy := with(savedUploadCard(1000, 2000), "recording", true)
	delete(legacy, "sync_batch_session_id")
	long := with(legacy, "audio_files", []any{map[string]any{
		"started_at": moment(46600), "chunk_timestamps": []any{46600, 50195}, "duration": 3600,
	}})
	for name, card := range map[string]map[string]any{
		"legacy":                           legacy,
		"legacy first chunk plus duration": with(with(long, "started_at", moment(46600)), "finished_at", moment(50200)),
		"completed sync":                   with(legacy, "record_lane_owner", "batch_sync_v1"),
		"completed final pass":             with(legacy, "record_lane_owner", "legacy_final_pass_v1"),
		"sync upload":                      with(savedUploadCard(1000, 1040), "record_lane_owner", "batch_sync_v1"),
		"final upload":                     with(savedUploadCard(1000, 1040), "record_lane_owner", "legacy_final_pass_v1"),
		"no lane":                          with(legacy, "record_audio_closed", false),
		"merged donor":                     with(legacy, "sync_merged_into", "other"),
		"merged uploads":                   with(savedUploadCard(1000, 2000), "sync_merged_from", []any{"other"}),
		"own":                              savedUploadCard(52000, 52040),
		"v3 complete":                      v3,
		"v3 failed":                        endedWithGap(v3, true),
		"v3 partial":                       endedWithGap(v3, false),
		"v3 silent":                        with(v3, "record_transcription_empty", map[string]any{"version": 1}),
		"v3 unlanded":                      with(v3, "record_units_landed_seal_at", nil),
		"v3 merged":                        with(v3, "sync_merged_from", []any{"donor"}),
		"assigned own":                     with(savedUploadCard(52000, 52040), "sync_merged_from", []any{}),
		"assigned earlier":                 with(savedUploadCard(1000, 2000), "sync_merged_from", []any{}),
		"failed after finish":              endedWithGap(earlier, true),
		"partial after finish":             endedWithGap(earlier, false),
		"earlier":                          savedUploadCard(1000, 2000),
		"failed":                           with(earlier, "record_upload_failed", true),
		"partial":                          with(earlier, "record_audio_partial", true),
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("saved", card)
			f.Plans.Clock = clock.System{}
			dueAt(t, f, 52000)
			f.exec(twoHours)
			if s := publishMinutes(t, f, 3); s != 30 || f.one(dueCount) != 0 || f.one(monthlyReserved) != 30 {
				t.Fatalf("published %v due %v reserved %v", s, f.one(dueCount), f.one(monthlyReserved))
			}
		})
	}
}

func TestDueScanDefersUnprovenOfflineAudio(t *testing.T) {
	for _, lane := range []string{"", "batch_sync_v1", "legacy_final_pass_v1"} {
		t.Run("opus/"+lane, func(t *testing.T) {
			// Two minute-long chunks. The encoded size suggested only 5.6s
			// for the last one and the last words stopped before the file.
			card := savedUploadCard(1000, 1070)
			delete(card, "sync_batch_session_id")
			card["recording"] = true
			card["audio_files"] = []any{map[string]any{"chunk_timestamps": []any{1000, 1060}, "duration": 65.6}}
			if lane != "" {
				card["record_lane_owner"] = lane
			}
			f := newCoverFixture(t)
			f.conversation("previous", card)
			f.Plans.Clock = clock.System{}
			dueAt(t, f, 1080)
			f.exec(age24)
			f.wantDeferred()
		})
		if lane != "" {
			t.Run("claimed/"+lane, func(t *testing.T) {
				f := newCoverFixture(t)
				card := savedUploadCard(1000, 1070)
				card["record_lane_owner"] = lane
				f.conversation("previous", card)
				f.Plans.Clock = clock.System{}
				dueAt(t, f, 1020)
				f.exec(age24)
				f.wantDeferred()
			})
		}
	}
}

func TestDueScanLegacySyncTail(t *testing.T) {
	for _, lane := range []string{"", "batch_sync_v1", "legacy_final_pass_v1"} {
		t.Run("whole segment/"+lane, func(t *testing.T) {
			card := savedUploadCard(1000, 1300)
			delete(card, "sync_batch_session_id")
			card["recording"] = true
			card["audio_files"] = []any{map[string]any{"chunk_timestamps": []any{1000}, "duration": 56}}
			if lane != "" {
				card["record_lane_owner"] = lane
			}
			f := newCoverFixture(t)
			f.Plans.Clock = clock.System{}
			f.conversation("previous", card)
			dueAt(t, f, 1400)
			dueAt(t, f, 2750)
			dueAt(t, f, 2801)
			f.exec(age24)
			if s := publishMinutes(t, f, 3); s != 30 || f.one(dueCount) != 2 || f.one(monthlyReserved) != 90 {
				t.Fatalf("published %v due %v reserved %v", s, f.one(dueCount), f.one(monthlyReserved))
			}
		})
	}
}

func TestDueScanDefersOpenOrOverlappingFailures(t *testing.T) {
	earlier := endedWithGap(with(recording(100, span{100, 200}), "finished_at", moment(200)), true)
	for name, card := range map[string]map[string]any{
		"live lane awaiting seal":                with(with(with(savedUploadCard(100, 200), "record_lane_owner", session.RecordLaneOwner), "recording", true), "record_audio_closed", false),
		"offline audio despite an empty archive": with(with(with(savedUploadCard(1000, 1040), "sync_batch_session_id", nil), "recording", true), "server_batch_audio_received", false),
		"legacy overlap":                         with(with(savedUploadCard(1000, 1040), "sync_batch_session_id", nil), "recording", true),
		"sync with open session":                 with(with(earlier, "record_lane_owner", "batch_sync_v1"), "record_upload_sessions", map[string]any{"s": 1}),
		"overlapping final pass":                 with(with(with(savedUploadCard(1000, 1040), "sync_batch_session_id", nil), "recording", true), "record_lane_owner", "legacy_final_pass_v1"),
		"active upload":                          with(earlier, "record_upload_sessions", map[string]any{"s": 1}),
		"active v3":                              with(with(earlier, "recording", true), "status", "in_progress"),
		"open status":                            with(earlier, "status", "in_progress"),
		"unknown status":                         with(earlier, "status", nil),
		"no reliable end":                        with(earlier, "finished_at", nil),
		"overlap":                                with(earlier, "finished_at", moment(1040)),
		"merged":                                 with(savedUploadCard(1000, 1040), "sync_merged_from", []any{"donor"}),
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("live", card)
			settlePhone(t, f, freshPhone)
			f.exec(age24)
			f.wantDeferred()
		})
	}
}

// finished_at can describe the last words even after the device uploaded
// more audio. The last file in the array need not have the latest end.
func TestDueScanWaitsThroughLastAudio(t *testing.T) {
	full := recording(900, span{900, 1100})
	card := with(with(full, "status", "completed"), "finished_at", moment(950))
	card["audio_files"] = append(as[[]any](card["audio_files"]), map[string]any{
		"chunk_spans": []any{map[string]any{"start": 900, "end": 940}},
	})
	for name, c := range map[string]map[string]any{
		"failed":     endedWithGap(card, true),
		"partial":    endedWithGap(card, false),
		"unlanded":   with(card, "record_units_landed_seal_at", nil),
		"silent":     with(card, "record_transcription_empty", map[string]any{"version": 1}),
		"v3 partial": with(endedWithGap(card, false), "recording", true),
		"legacy":     with(with(card, "record_units_landed_seal_at", nil), "audio_files", []any{map[string]any{"chunk_timestamps": []any{990, 900}, "duration": 60}}),
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("live", c)
			settlePhone(t, f, freshPhone)
			f.exec(age24)
			f.wantDeferred()
			f.exec(nextMinute)
			var refunds int
			f.observeRepeat = func(outcome string, seconds float64) {
				if outcome == "repeat" && seconds == 30 {
					refunds++
				}
			}
			f.conversation("live", full)
			if s := publishMinutes(t, f, 2); s != 0 || f.one(dueCount) != 0 || f.one(monthlyReserved) != 0 {
				t.Fatalf("late proof: published %v due %v reserved %v", s, f.one(dueCount), f.one(monthlyReserved))
			}
			if refunds != 1 {
				t.Fatalf("got %d refunds for 30 seconds, want one", refunds)
			}
		})
	}
}

// An overdue pass can read past failed splits, but the file behind them
// still needs proof. On its next turn a different replica can find its words.
func TestDueScanCrowdedArchiveWaitsForProof(t *testing.T) {
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.leftovers(recordedReads + 5)
	f.exec(age24)
	full := with(recording(900, span{900, 1100}), "record_lane_owner", session.RecordLaneOwner)
	open := with(with(full, "record_units_landed_seal_at", nil), "server_batch_audio_end", 950.0)
	f.conversation("live", open)
	if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.wantDeferred()
	f.conversation("live", full)
	f.exec(nextMinute)
	other := New(f.pool, f.queue)
	other.Plans = f.Plans
	if err := other.ResolveOverdueSpeech(t.Context()); err != nil {
		t.Fatal(err)
	}
	if f.one(dueCount) != 0 || f.one(countedSpeech) != 0 || f.one(monthlyReserved) != 0 {
		t.Fatal("late proof did not release the reservation without charging")
	}
}
