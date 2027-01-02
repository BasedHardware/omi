package sessionstore

import (
	"context"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const countedSpeech = "SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE request_key LIKE 'speech:%'"

func TestOverdueSpeech(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name                   string
		overdue, repeat        bool
		due, counted, reserved float64
	}{
		{"idle", true, false, 0, 30, 30},
		{"repeat", true, true, 0, 0, 0},
		{"young repeat", false, true, 1, 0, 30},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newCoverFixture(t)
			settlePhone(t, f, freshPhone)
			if tc.repeat {
				f.conversation("live", recording(900, span{900, 1100}))
			}
			if tc.overdue {
				f.exec(twoHours)
			}
			for range 2 {
				if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
					t.Fatal(err)
				}
			}
			if f.one(dueCount) != tc.due || f.one(countedSpeech) != tc.counted || f.one(monthlyReserved) != tc.reserved {
				t.Fatal("unexpected pending speech, charge or reserve")
			}
		})
	}
}

// leftovers are the empty rows of failed splits, all ahead of the phone file at 1000 s.
func (f coverFixture) leftovers(n int) {
	f.t.Helper()
	writer := f.docs.Raw.BulkWriter(f.t.Context())
	for i := range n {
		row := map[string]any{"started_at": moment(100 + float64(i)/10), "status": "in_progress", "source": "omi", "client_device_id": iPhone,
			"record_lane_owner": "batch_live_v1", "server_batch_audio_received": false}
		if _, err := writer.Set(f.docs.Raw.Doc(fmt.Sprintf("users/owner/conversations/empty-%d", i)), row); err != nil {
			f.t.Fatal(err)
		}
	}
	writer.End()
}

// More empty rows than a normal lookup reads must not keep a file from its answer.
func TestOverdueSpeechReadsPastLeftovers(t *testing.T) {
	t.Parallel()
	for _, repeat := range []bool{false, true} {
		t.Run(fmt.Sprint("repeat ", repeat), func(t *testing.T) {
			f := newCoverFixture(t)
			settlePhone(t, f, freshPhone)
			f.leftovers(recordedReads + 5)
			if repeat {
				f.conversation("live", recording(900, span{900, 1100}))
			}
			f.exec(twoHours)
			// A publication's own look stops at its limit and decides nothing.
			if err := f.resolveSpeech(t.Context(), "owner", heldReleaseTime, &recordingLook{limit: recordedReads}); err != nil {
				t.Fatal(err)
			}
			if f.one(dueCount) != 1 {
				t.Fatal("a cut-off lookup decided the file")
			}
			f.exec(nextMinute)
			if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
				t.Fatal(err)
			}
			if want := map[bool]float64{false: 30, true: 0}[repeat]; f.one(dueCount) != 0 || f.one(countedSpeech) != want {
				t.Fatalf("pending %v, counted %v, want 0 and %v", f.one(dueCount), f.one(countedSpeech), want)
			}
			if _, ok := f.crowded["owner"]; !ok {
				t.Fatal("the full look was not noted")
			}
		})
	}
}

func TestOverdueSpeechReadsACrowdedOwnerOnceAnHour(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.exec(twoHours)
	f.noteCrowded("owner")
	if err := f.ResolveOverdueSpeech(t.Context()); err != nil || f.one(dueCount) != 1 {
		t.Fatalf("a second look within the hour: %v", err)
	}
	f.crowded["owner"] = f.Plans.Clock.Now().Add(-61 * time.Minute)
	if err := f.ResolveOverdueSpeech(t.Context()); err != nil || f.one(dueCount) != 0 {
		t.Fatalf("no look after an hour: %v", err)
	}
}

// Only a recording that can still get words over the file's seconds keeps it waiting.
func TestOverdueSpeechWaitsForAnOpenRecording(t *testing.T) {
	t.Parallel()
	open := map[string]any{"started_at": moment(900), "finished_at": moment(900), "status": "in_progress", "source": "omi", "client_device_id": iPhone,
		"record_lane_owner": "batch_live_v1", "server_batch_audio_received": true}
	closed := with(with(with(with(open, "status", "completed"), "record_audio_closed", true), "record_sealed_at", 1200.0), "server_batch_audio_end", 1100.0)
	for name, tc := range map[string]struct {
		row   map[string]any
		waits bool
	}{
		"open with sound":             {open, true},
		"open, never got sound":       {with(open, "server_batch_audio_received", false), false},
		"open, sound without a flag":  {with(with(open, "server_batch_audio_received", nil), "audio_files", []any{map[string]any{}}), true},
		"open on another phone":       {with(open, "client_device_id", "other"), false},
		"open but deleted":            {with(open, "deleted", true), false},
		"open, sound just before":     {with(open, "server_batch_audio_end", 950.0), true},
		"open, quiet for hours":       {with(with(with(open, "started_at", moment(-9000)), "finished_at", moment(-8000)), "server_batch_audio_end", -8000.0), false},
		"sealed upload, no flag":      {with(closed, "server_batch_audio_received", nil), true},
		"sealed, flag says no sound":  {with(closed, "server_batch_audio_received", false), true},
		"sealed, archive was empty":   {with(with(closed, "server_batch_audio_received", false), "server_batch_audio_closed", true), false},
		"reopened by late sound":      {with(with(with(closed, "record_units_landed_seal_at", 1200.0), "record_audio_closed", false), "record_audio_partial", map[string]any{"version": 1}), true},
		"landed with a gap":           {with(with(closed, "record_units_landed_seal_at", 1200.0), "record_audio_partial", map[string]any{"version": 1}), false},
		"starts after the file":       {with(open, "started_at", moment(1050)), false},
		"closed, words still to land": {closed, true},
		"closed before the file":      {with(closed, "server_batch_audio_end", 950.0), false},
		"landed with no words":        {with(closed, "record_units_landed_seal_at", 1200.0), false},
		"kept without words":          {with(closed, "retained_without_transcription_at", moment(1300)), false},
		"finished live":               {with(with(closed, "record_lane_owner", nil), "audio_files", []any{map[string]any{}}), false},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			settlePhone(t, f, freshPhone)
			f.conversation("live", tc.row)
			f.exec(twoHours)
			if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
				t.Fatal(err)
			}
			if waits := f.one(dueCount) == 1; waits != tc.waits {
				t.Fatalf("waits %v, want %v", waits, tc.waits)
			}
		})
	}
}

func TestOverdueSpeechConcurrent(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.exec(twoHours)
	other := New(f.pool, f.queue)
	other.Plans = f.Plans
	var wg sync.WaitGroup
	for _, s := range []*Store{f.Store, other} {
		wg.Go(func() {
			if err := s.ResolveOverdueSpeech(t.Context()); err != nil {
				t.Error(err)
			}
		})
	}
	wg.Wait()
	if f.one(dueCount) != 0 || f.one(countedSpeech) != 30 {
		t.Fatal("expected exactly one charge")
	}
}

func TestOverdueSpeechPassesBlockedOwners(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	for i := range 10 {
		uid := fmt.Sprintf("blocked%d", i)
		if _, err := f.docs.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{}); err != nil {
			t.Fatal(err)
		}
		admitWithMetadata(t, f.Store, uid, 1000, 40, freshPhone, &session.AllowanceClaim{Period: thisMonth(), Seconds: 40})
		settleNext(t, f.Store, uid, session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
		if err := f.takeRecordingRead(t.Context(), uid); err != nil {
			t.Fatal(err)
		}
	}
	f.exec(twoHours)
	for _, want := range []float64{11, 10, 0} {
		if want == 0 {
			f.exec(nextMinute)
		}
		if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
			t.Fatal(err)
		}
		if got := f.one(dueCount); got != want {
			t.Fatalf("pending %v, want %v", got, want)
		}
	}
}

func TestOverdueSpeechContinuesAfterOwnerError(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	admitWithMetadata(t, f.Store, "neighbour", 1000, 40, freshPhone, &session.AllowanceClaim{Period: thisMonth(), Seconds: 40})
	settleNext(t, f.Store, "neighbour", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	f.exec(twoHours)
	f.exec(`UPDATE session_chunks SET metadata=metadata-'free_period' WHERE uid='neighbour'`)
	err := f.ResolveOverdueSpeech(t.Context())
	if err == nil || f.one(dueCount) != 1 || f.one(countedSpeech) != 30 {
		t.Fatal("failed owner should stay pending and next owner should count")
	}
}

func TestOverdueSpeechIndex(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := tx.Rollback(context.Background()); err != nil {
			t.Error(err)
		}
	}()
	// Production already has this index. The migration arrives in #30851.
	if _, err := tx.Exec(ctx, `CREATE INDEX IF NOT EXISTS session_speech_due ON session_chunks(uid,capture_start_s,chunk_key)
 WHERE state='complete' AND metadata ? 'speech_due';
 SET LOCAL enable_seqscan=off`); err != nil {
		t.Fatal(err)
	}
	var plan string
	if err := tx.QueryRow(ctx, "EXPLAIN (FORMAT JSON) "+overdueOwnersSQL, "").Scan(&plan); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(plan, "session_speech_due") {
		t.Fatal("overdue owner query missed partial index")
	}
}
