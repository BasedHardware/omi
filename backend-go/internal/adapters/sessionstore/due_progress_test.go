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

// A publication, then a settlement-driven release, every minute.
func TestDueScanLeavesTurnsForHeldAudio(t *testing.T) {
	for _, stuck := range []string{"none", "open", "failed", "partial"} {
		f := newCoverFixture(t)
		f.Plans.Clock = clock.System{}
		card := with(recording(900, span{900, 1100}), "finished_at", moment(1100))
		heldStart := 5000.0
		switch stuck {
		case "open":
			heldStart = 7e6 // An open recording has no reliable end.
			f.conversation("live", with(card, "record_audio_closed", false))
		case "failed":
			f.conversation("live", with(card, "record_upload_failed", true))
		case "partial":
			f.conversation("live", with(card, "record_audio_partial", true))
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
		if (stuck != "none" && f.one(dueCount) != 1) || held != 1 || f.one("SELECT count(*) FROM session_chunks WHERE ready_at='infinity'") != 0 {
			t.Fatalf("held audio did not advance, overdue stuck %v", stuck)
		}
	}
}

func savedUploadCard(start, end float64) map[string]any {
	return map[string]any{"started_at": moment(start), "finished_at": moment(end), "source": "omi", "client_device_id": iPhone,
		"has_content": true, "status": "completed", "recording": false, "session_binding": "x",
		"audio_files": []any{map[string]any{"id": "a", "chunk_timestamps": []any{start}, "duration": end - start}}}
}

func TestDueScanIgnoresSavedUploadsAndEndedFailures(t *testing.T) {
	earlier := with(recording(-50000, span{-50000, -49000}), "finished_at", moment(-49000))
	for name, card := range map[string]map[string]any{
		"own":     savedUploadCard(1000, 1040),
		"earlier": savedUploadCard(-50000, -49000),
		"failed":  with(earlier, "record_upload_failed", true),
		"partial": with(earlier, "record_audio_partial", true),
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("saved", card)
			settlePhone(t, f, freshPhone)
			f.exec(twoHours)
			if s := publishMinutes(t, f, 3); s != 30 || f.one(dueCount) != 0 || f.one(monthlyReserved) != 30 {
				t.Fatalf("published %v due %v reserved %v", s, f.one(dueCount), f.one(monthlyReserved))
			}
		})
	}
}
