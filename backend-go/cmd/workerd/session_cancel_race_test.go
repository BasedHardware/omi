package main

import (
	"context"
	"encoding/json"
	"math/rand/v2"
	"net/http"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// lock opens another transaction of the server that holds what the statement locks for the owner.
func (f *recordFixture) lock(statement string) pgx.Tx {
	f.t.Helper()
	tx, err := f.pool.Begin(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	if _, err = tx.Exec(f.t.Context(), statement, f.uid); err != nil {
		f.t.Fatal(err)
	}
	return tx
}

// commit lets the transaction finish its work once the request waits for it.
func (f *recordFixture) commit(tx pgx.Tx, answer chan cancelReply, change string) {
	f.t.Helper()
	for f.count("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'") == 0 {
		select {
		case got := <-answer:
			f.t.Fatalf("did not wait: %+v", got)
		case <-time.After(2 * time.Millisecond):
		}
	}
	if _, err := tx.Exec(f.t.Context(), change); err != nil {
		f.t.Fatal(err)
	}
	if err := tx.Commit(f.t.Context()); err != nil {
		f.t.Fatal(err)
	}
}

// The request decides on what the server's other work left behind, never on what was there before it.
func TestOwnerCancelWaitsForWorkThatBeganFirst(t *testing.T) {
	const held = `UPDATE session_chunks SET metadata=metadata||'{"hold_content":"x"}'`
	for name, tc := range map[string]struct{ lock, change string }{
		"another upload of the audio": {"SELECT pg_advisory_xact_lock_shared(" + pg.SessionPrivacyLockKey + ")", "UPDATE session_chunks SET upload_ids=upload_ids||'bp_go_other'::text"},
		"a release":                   {"SELECT FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE", held},
		"a publication":               {"SELECT FROM sessions WHERE uid=$1 FOR NO KEY UPDATE", "UPDATE sessions SET first_flush_started_at=now()"},
		"a worker":                    {"SELECT FROM session_chunks WHERE uid=$1 FOR UPDATE", held},
	} {
		t.Run(name, func(t *testing.T) {
			f, _, handle := newUpload(t)
			f.settle()
			tx, answer := f.lock(tc.lock), make(chan cancelReply, 1)
			go func() { answer <- f.cancel(handle) }()
			f.commit(tx, answer, tc.change)
			if got := <-answer; !got.is(sessionstore.CancelBusy, false) || f.stopped() != 0 {
				t.Fatalf("%d stopped: %+v", f.stopped(), got)
			}
		})
	}
	t.Run("a close that moves the audio", func(t *testing.T) {
		f, _, handle := newUpload(t)
		f.settle()
		f.exec("INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ($1,'next',0,1)", f.uid)
		closing, writing := f.lock("SELECT FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE"), f.lock("SELECT FROM sessions WHERE uid=$1 AND session_id='next' FOR NO KEY UPDATE")
		answer := make(chan cancelReply, 1)
		go func() { answer <- f.cancel(handle) }()
		f.commit(closing, answer, "UPDATE session_chunks SET session_id='next'")
		f.commit(writing, answer, "UPDATE sessions SET first_flush_started_at=now() WHERE session_id='next'")
		if got := <-answer; !got.is(sessionstore.CancelBusy, false) || f.stopped() != 0 {
			t.Fatalf("%d stopped: %+v", f.stopped(), got)
		}
	})
}

// cancelStorm sends, transcribes, publishes, erases and deletes the same audio all at once.
type cancelStorm struct {
	*recordFixture
	wire sessionAdmissionWire
	end  time.Time

	mu       sync.Mutex
	outcomes map[sessionstore.CancelOutcome]int
	last     error           // of a publication
	taken    map[string]bool // uploads that the server accepted
	deleted  map[string]bool // and those that it said are gone
}

func (s *cancelStorm) run(wg *sync.WaitGroup, workers int, step func()) {
	for range workers {
		wg.Go(func() {
			for time.Now().Before(s.end) && !s.t.Failed() {
				step()
			}
		})
	}
}

// try runs one step in the owner's scope. A step that lost a race is not an error of this test.
func (s *cancelStorm) try(step func(queue.Admitting) error) {
	if err := s.queue.Tenant(s.t.Context(), s.uid, func(sc *queue.Scope) error { return step(sc.Admitting()) }); err != nil {
		return
	}
}

func (s *cancelStorm) upload(at ...float64) string {
	code, handle := s.send(s.wire, at...)
	s.mu.Lock()
	defer s.mu.Unlock()
	s.taken[handle] = s.taken[handle] || code == http.StatusOK
	return handle
}

// remove sends an upload that shares half of its audio with another, and deletes it twice at a random moment.
func (s *cancelStorm) remove() {
	at := float64(rand.IntN(4000)) * 600
	handle := s.upload(at, at+60)
	time.Sleep(time.Duration(rand.IntN(400)) * time.Millisecond)
	var both sync.WaitGroup
	for range 2 {
		both.Go(func() {
			got := s.cancel(handle)
			s.mu.Lock()
			defer s.mu.Unlock()
			s.outcomes[got.Outcome]++
			if got.Outcome == sessionstore.CancelStopped {
				s.deleted[handle] = true
			}
		})
	}
	if rand.IntN(3) == 0 {
		s.upload(at + 60)
	}
	both.Wait()
	s.upload(at, at+60)
}

func (s *cancelStorm) transcribe() {
	leases, err := s.store.Claim(s.t.Context(), session.GPU, 4, 400, time.Minute)
	if err != nil {
		s.t.Errorf("claim: %v", err)
	}
	s.try(func(a queue.Admitting) error {
		for _, held := range leases {
			if granted, err := s.store.Authorize(s.t.Context(), a, held.Chunk.Key, held.Reservation()); err != nil || !granted {
				continue
			}
			time.Sleep(time.Duration(rand.IntN(60)) * time.Millisecond)
			if _, err := s.store.Settle(s.t.Context(), a, held.Chunk.Key, held.Reservation(),
				session.Result{Payload: json.RawMessage(cancelFixtureResult), SpeechSeconds: 3.5, Paid: true}); err != nil {
				continue
			}
		}
		return nil
	})
}

// publish writes what is due and returns how many sessions could not be written.
func (s *cancelStorm) publish() (due, failed int) {
	targets, err := s.store.PublicationTargets(s.t.Context(), time.Now().Add(time.Hour), 64)
	if err != nil {
		s.t.Errorf("targets: %v", err)
	}
	for _, target := range targets {
		s.try(func(a queue.Admitting) error {
			if err := s.store.Publish(s.t.Context(), a, target.ID, time.Now().Add(time.Hour), s.runtime.writer); err != nil {
				failed++
				s.last = err
			}
			return nil
		})
	}
	return len(targets), failed
}

func (s *cancelStorm) clean() {
	if _, err := s.privacy.Purge(s.t.Context(), sessionprivacy.Eraser{Begin: noHold,
		Remove: func(context.Context, string, string) error { return nil }}); err != nil {
		s.t.Errorf("cleanup: %v", err)
	}
}

// check compares every conversation with the text that the database says it has.
func (s *cancelStorm) check() (cards int) {
	rows, err := s.pool.Query(s.t.Context(), `SELECT COALESCE(s.conversation_id,s.session_id),count(c.*) FILTER (WHERE c.result IS NOT NULL)
		FROM sessions s LEFT JOIN session_chunks c USING(uid,session_id) GROUP BY 1`)
	if err != nil {
		s.t.Fatal(err)
	}
	defer rows.Close()
	for rows.Next() {
		var id string
		var want, got int
		if err := rows.Scan(&id, &want); err != nil {
			s.t.Fatal(err)
		}
		if s.db.Exists(s.t, "users/"+s.uid+"/conversations/"+id) {
			cards++
			got = len(s.texts(s.conversation(id)))
		}
		if got != want {
			s.t.Errorf("a conversation has %d lines, the database %d", got, want)
		}
	}
	return cards
}

// answers asks for every upload again: the deleted ones stay deleted, and all others have their text.
func (s *cancelStorm) answers() (kept int) {
	for handle, taken := range s.taken {
		want := sessionstore.CancelPublished
		switch {
		case s.deleted[handle]:
			want = sessionstore.CancelStopped
			if got := s.poll(handle); got.Reason != "owner_cancelled" || got.Result != nil && len(got.Result.New)+len(got.Result.Updated) > 0 {
				s.t.Errorf("a deleted upload names a conversation: %+v", got)
			}
		case !taken:
			continue
		default:
			kept++
		}
		if got := s.cancel(handle); got.Outcome != want {
			s.t.Errorf("answers %q, want %q", got.Outcome, want)
		}
	}
	return kept
}

// Whatever happens at the same time, a deleted upload stays deleted, its answer never changes, and no
// other upload loses or doubles a word.
func TestOwnerCancelBesideEverythingElse(t *testing.T) {
	f, wire, _ := newUpload(t)
	s := &cancelStorm{recordFixture: f, wire: wire, end: time.Now().Add(6 * time.Second),
		outcomes: make(map[sessionstore.CancelOutcome]int), taken: map[string]bool{}, deleted: map[string]bool{}}
	var wg sync.WaitGroup
	s.run(&wg, 3, s.remove)
	s.run(&wg, 3, s.transcribe)
	s.run(&wg, 1, func() { s.publish() })
	s.run(&wg, 1, s.clean)
	wg.Wait()
	if s.outcomes[sessionstore.CancelStopped] == 0 || s.outcomes[sessionstore.CancelPublished] == 0 || s.outcomes[sessionstore.CancelAbsent] != 0 {
		t.Fatalf("not every case was met: %v", s.outcomes)
	}
	for range 60 {
		s.transcribe()
		if due, failed := s.publish(); due == 0 || failed == due {
			break
		}
	}
	if due, failed := s.publish(); due != 0 {
		t.Errorf("%d sessions are still due, %d of them fail, the last one with %v", due, failed, s.last)
	}
	if n := f.count(`SELECT count(*) FROM session_chunks WHERE metadata ? 'owner_cancelled'
		AND (state NOT IN ('failed','silent') OR result IS NOT NULL OR object_uri IS NOT NULL AND staging_purge_at IS NULL)`); n != 0 {
		t.Errorf("%d stopped pieces are live", n)
	}
	cards := s.check()
	kept := s.answers()
	t.Logf("%v, %d deleted, %d kept, %d conversations", s.outcomes, len(s.deleted), kept, cards)
}
