package main

import (
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f *recordFixture) setRetention(present bool, marker any) {
	f.t.Helper()
	row := f.recording()
	const field = "retained_without_transcription_at"
	if present {
		row[field] = marker
	} else {
		delete(row, field)
	}
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(f.t.Context(), row); err != nil {
		f.t.Fatal(err)
	}
}

func TestRetainedNativeAdmissionAndGrant(t *testing.T) {
	f := openRecordFixture(t, nil)
	wire := sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}
	for _, value := range []any{nil, false, "bad", time.Unix(9999, 0)} {
		f.setRetention(true, value)
		if code := f.admit(wire); code != http.StatusForbidden || f.count("SELECT count(*) FROM sessions") != 0 {
			t.Fatalf("marked admission %d", code)
		}
	}
	f.setRetention(false, nil)
	if f.admit(wire) != http.StatusOK {
		t.Fatal("unmarked refused")
	}
	f.setRetention(true, false)
	if f.admit(wire) != http.StatusForbidden || f.count("SELECT count(*) FROM session_chunks") != 1 {
		t.Fatal("replay changed custody")
	}
	// Same bytes and capture time, but the retry supplies an unmarked target.
	// The persisted chunk still belongs to the retained recording.
	replay := recordAdmission(f.audio, wire)
	replay.Chunks[0].Meta.ConversationID = "different"
	if got := f.post(f.uid, replay); got != http.StatusForbidden {
		t.Fatalf("canonical replay: %d", got)
	}
	leases, err := f.store.Claim(t.Context(), session.GPU, 1, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v", err)
	}
	held := leases[0]
	f.scope(func(a queue.Admitting) error {
		granted, err := f.store.Authorize(t.Context(), a, held.Chunk.Key, held.Reservation())
		if granted {
			t.Fatal("authorized retained recording")
		}
		return err
	})
}

func TestRetainedNativePublicationAndPromotion(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
		t.Fatal("admit")
	}
	f.settle()
	publish := func(want error) {
		t.Helper()
		f.scope(func(a queue.Admitting) error {
			err := f.store.Publish(ctx, a, f.sid, time.Now(), f.runtime.records.writer)
			if !errors.Is(err, want) {
				t.Fatalf("publish %v, want %v", err, want)
			}
			return nil
		})
	}
	for range 2 {
		f.setRetention(true, nil)
		publish(session.ErrRetained)
		if f.ops["record/write"] != 0 || f.state().flushed != 0 {
			t.Fatal("published retained recording")
		}
		f.setRetention(false, nil)
		publish(nil)
	}
	f.setRetention(true, "bad")
	if err := f.runtime.promote(ctx); err != nil || f.state().finished {
		t.Fatalf("promoted after marker: %v", err)
	}
	f.scope(func(a queue.Admitting) error {
		outbox := batchfollow.SessionOutbox{Docs: f.db.Store}
		got, err := outbox.EnqueueSession(ctx, a, session.Session{Kind: session.NativeRecord, UID: f.uid, ID: f.sid, ConversationID: "recording"}, time.Now())
		if got != session.SummaryParked {
			t.Fatalf("summary: %v", got)
		}
		return err
	})
	f.setRetention(false, nil)
	if err := f.runtime.promote(ctx); err != nil || !f.state().finished || f.ops["record/write"] != 1 {
		t.Fatalf("rollback: %v", err)
	}
}
