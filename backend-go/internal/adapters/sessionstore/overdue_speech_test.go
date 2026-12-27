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

func TestOverdueSpeechConcurrent(t *testing.T) {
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

func blockedOwners(t *testing.T) coverFixture {
	t.Helper()
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	for i := range 10 {
		uid := fmt.Sprintf("blocked%d", i)
		if _, err := f.docs.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{}); err != nil {
			t.Fatal(err)
		}
		admitWithMetadata(t, f.Store, uid, 1000, 40, freshPhone, &session.AllowanceClaim{Period: thisMonth(), Seconds: 40})
		settleNext(t, f.Store, uid, session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
		if _, err := f.takeRecordingRead(t.Context(), uid, false); err != nil {
			t.Fatal(err)
		}
	}
	return f
}

func TestOverdueSpeechDoesNotBlockAdmissionBehindTheCursor(t *testing.T) {
	f := blockedOwners(t)
	f.exec(age24)
	if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
		t.Fatal(err)
	}
	if f.one(dueCount) != 1 || f.one(monthlyReserved) != 30 {
		t.Fatal("expected owner on the second page")
	}
	waitingFor(t, f.Store, "owner", map[string]float64{})
	left, known, err := ownerLeft(t.Context(), f.pool, "owner", thisMonth(), time.Now())
	if err != nil || !known || left != 40 {
		t.Fatalf("balance %v known %t error %v", left, known, err)
	}
	claim := &session.AllowanceClaim{Period: thisMonth(), Seconds: 30}
	admitWithMetadata(t, f.Store, "owner", 2000, 30, iPhoneClip, claim)
	if f.one(othersFreed) != 1 {
		t.Fatal("admission waited for the second page")
	}
	if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
		t.Fatal(err)
	}
	if f.one(dueCount) != 0 || f.one(monthlyReserved) != 30 || f.one(countedSpeech) != 0 {
		t.Fatal("incorrect balance after the second page")
	}
	admitWithMetadata(t, f.Store, "owner", 3000, 30, iPhoneClip, claim)
	if chunkSeconds(t, f.Store, "owner", true) != 30 {
		t.Fatal("the same credit funded another file")
	}
}

func TestOverdueSpeechCannotCountAcrossTheDeadline(t *testing.T) {
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.exec(age24)
	// Simulate a worker which started a negative lookup just before the
	// deadline. It has the original settlement but a stale age decision.
	d := dueFile{period: thisMonth(), pastGrace: true}
	if err := f.pool.QueryRow(t.Context(), "SELECT chunk_key,settled_at FROM session_chunks WHERE metadata ? 'speech_due'").Scan(&d.key, &d.settled); err != nil {
		t.Fatal(err)
	}
	if err := f.applyDue(t.Context(), "owner", []dueFile{d}, map[session.IdempotencyKey]float64{d.key: 0}); err != nil {
		t.Fatal(err)
	}
	if f.one(countedSpeech) != 0 || f.one(dueCount) != 1 {
		t.Fatal("late answer charged expired speech")
	}
	if err := f.ResolveOverdueSpeech(t.Context()); err != nil {
		t.Fatal(err)
	}
	if f.one(monthlyReserved) != 0 || f.one(dueCount) != 0 {
		t.Fatal("late answer prevented expiry")
	}
}

func TestOverdueSpeechPassesBlockedOwners(t *testing.T) {
	f := blockedOwners(t)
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
