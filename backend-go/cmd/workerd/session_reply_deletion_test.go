package main

import (
	"cmp"
	"context"
	"errors"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const erasedChunkSQL = `SELECT c.state='failed' AND c.result IS NULL AND c.speech_seconds=0 AND c.paid AND c.settled_at IS NOT NULL
	AND c.reservation IS NULL AND c.reserved_at IS NULL AND c.authorized_at IS NULL AND c.lease_until IS NULL AND c.result_revision IS NULL
	AND NOT c.metadata ?| ARRAY['vendor_job','speech_due'] AND s.revision=0 AND s.dirty_since IS NULL AND s.last_result_at IS NULL
	AND NOT EXISTS (SELECT FROM owner_usage WHERE paid_calls<>0 OR speech_seconds<>0) AND NOT EXISTS (SELECT FROM session_audio_reservations)
	FROM session_chunks c JOIN sessions s USING(uid,session_id)`

// paidAnswer is one way in which the answer to a paid call reaches the row.
type paidAnswer struct {
	route  session.Route
	saved  bool // the reply is on the row before the deletion
	passes bool // it passes over a busy session instead of waiting
	result session.Result
	write  func(context.Context, *handoverFixture, sessionstore.Lease, session.Result) error
}

func paidAnswers() map[string]paidAnswer {
	words := session.Result{Payload: []byte(`{"words":[{"word":"secret"}]}`), SpeechSeconds: 1, Paid: true}
	settle := func(ctx context.Context, f *handoverFixture, held sessionstore.Lease, result session.Result) error {
		return f.gpu.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			_, err := f.gpu.store.Settle(ctx, sc.Admitting(), held.Chunk.Key, held.Reservation(), result)
			return err
		})
	}
	return map[string]paidAnswer{
		"a reply being saved": {route: session.Soniox, result: words, write: func(ctx context.Context, f *handoverFixture, held sessionstore.Lease, result session.Result) error {
			return f.gpu.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				return f.gpu.store.RecordVendorReceipt(ctx, sc.Admitting(), held.Chunk.Key, held.Reservation(), result)
			})
		}},
		"a saved reply":     {route: session.Modulate, saved: true, result: words, write: settle},
		"words of the GPU":  {route: session.GPU, result: words, write: settle},
		"no words at all":   {route: session.GPU, result: session.Result{Paid: true}, write: settle},
		"a replay":          {route: session.Modulate, saved: true, passes: true, result: words, write: replaySaved},
		"a replay by route": {route: session.Soniox, saved: true, passes: true, result: words, write: replaySaved},
	}
}

func replaySaved(ctx context.Context, f *handoverFixture, held sessionstore.Lease, _ session.Result) error {
	replayed, err := f.gpu.store.ReplayVendorReceipt(ctx, held.Chunk.Route)
	if err == nil && !replayed {
		err = errNothingReplayed
	}
	return err
}

// eraseAll finds every inferred deletion confirmed.
var eraseAll = sessionprivacy.Eraser{Begin: noHold, Remove: func(context.Context, string, string) error { return nil },
	Verify: func(context.Context, string, string) (sessionprivacy.Verdict, error) {
		return sessionprivacy.VerdictDeleted, nil
	}}

var errNothingReplayed = errors.New("nothing replayed")

// grantPaid admits a chunk that a paid call is out for, or whose reply is saved already.
func (f *handoverFixture) grantPaid(ctx context.Context, answer paidAnswer) sessionstore.Lease {
	f.t.Helper()
	f.admitVendor(answer.route)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"/transcriptions/one"}'`)
	leases, err := f.gpu.store.Claim(ctx, answer.route, 1, 7200, time.Minute)
	if err != nil || len(leases) != 1 {
		f.t.Fatal("claim", err)
	}
	held := leases[0]
	f.tenant(func(a queue.Admitting) error {
		ok, authErr := f.gpu.store.Authorize(ctx, a, held.Chunk.Key, held.Reservation())
		if authErr == nil && !ok {
			authErr = session.ErrLease
		}
		if authErr == nil && answer.saved {
			authErr = f.gpu.store.RecordVendorReceipt(ctx, a, held.Chunk.Key, held.Reservation(), answer.result)
		}
		return authErr
	})
	return held
}

// hold keeps a transaction open until it is released, or until the test fails: the pool waits for it when it closes.
func (f *handoverFixture) hold(ctx context.Context, query string) (release func()) {
	f.t.Helper()
	tx, err := f.pool.Begin(ctx)
	if err != nil {
		f.t.Fatal(err)
	}
	release = sync.OnceFunc(func() {
		if undo := tx.Rollback(context.WithoutCancel(ctx)); undo != nil && !errors.Is(undo, pgx.ErrTxClosed) {
			f.t.Error(undo)
		}
	})
	f.t.Cleanup(release)
	if _, err = tx.Exec(ctx, query); err != nil {
		f.t.Fatal(err)
	}
	return release
}

func (f *handoverFixture) holds(ctx context.Context, query, otherwise string) {
	f.t.Helper()
	var ok bool
	if err := f.pool.QueryRow(ctx, query).Scan(&ok); err != nil || !ok {
		var rows string
		if rowErr := f.pool.QueryRow(ctx, `SELECT concat((SELECT jsonb_agg(to_jsonb(c)-'result') FROM session_chunks c),(SELECT jsonb_agg(s) FROM sessions s),
			(SELECT jsonb_agg(p) FROM session_privacy_purges p),(SELECT jsonb_agg(u) FROM owner_usage u))`).Scan(&rows); rowErr != nil {
			f.t.Error(rowErr)
		}
		f.t.Fatalf("%s: %v\n%s", otherwise, err, rows)
	}
}

func (f *handoverFixture) lockWaits(ctx context.Context, want int) {
	f.t.Helper()
	for waiting := 0; waiting != want; time.Sleep(5 * time.Millisecond) {
		if err := f.pool.QueryRow(ctx, "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'").Scan(&waiting); err != nil {
			f.t.Fatalf("%d of %d writers wait: %v", waiting, want, err)
		}
	}
}

// cleaned runs the deletion to its end and expects nothing of the recording to be left.
func (f *handoverFixture) cleaned(ctx context.Context) {
	f.t.Helper()
	for range 2 { // The first pass fences and waits for the lease.
		f.exec("UPDATE session_privacy_purges SET retry_at=now()")
		if _, err := f.privacy.Purge(ctx, eraseAll); err != nil {
			f.t.Fatal(err)
		}
	}
	f.holds(ctx, "SELECT (SELECT count(*) FROM session_chunks)+(SELECT count(*) FROM sessions)=0", "the cleanup left something")
}

// wantRefused expects the answer to close its chunk without the text.
func (f *handoverFixture) wantRefused(ctx context.Context, err error) {
	f.t.Helper()
	if err != nil && !errors.Is(err, session.ErrDeleted) {
		f.t.Fatal(err)
	}
	f.holds(ctx, erasedChunkSQL, "the answer of a deleted recording left more than its paid mark")
}

func TestTheAnswerOfADeletedRecordingIsRefused(t *testing.T) {
	notice := func(ctx context.Context, f *handoverFixture, id string) error {
		return f.privacy.EnqueueConversation(ctx, "owner", id)
	}
	found := func(ctx context.Context, f *handoverFixture, _ string) error { return f.set(ctx, "deleted_at=now()") }
	for name, answer := range paidAnswers() {
		for how, deletion := range map[string]struct {
			bind, id string
			delete   func(context.Context, *handoverFixture, string) error
			kept     bool // another card owns the recording, so this deletion erases nothing
		}{
			"by its own id":           {"conversation_id=NULL", "", notice, false},
			"by its card":             {"conversation_id='card'", "card", notice, false},
			"by its live card":        {"target_conversation_id='live'", "live", notice, false},
			"by its id under a card":  {"conversation_id='card'", "", notice, true},
			"found by a publication":  {"conversation_id='card'", "card", found, false},
			"by its card, and fenced": {"conversation_id='card'", "card", fencedNotice, false},
		} {
			t.Run(name+" "+how, func(t *testing.T) {
				f := newHandoverFixture(t)
				ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
				defer cancel()
				registry := countInferred(t, f.gpu.store)
				held := f.grantPaid(ctx, answer)
				if err := errors.Join(f.set(ctx, deletion.bind), deletion.delete(ctx, f, cmp.Or(deletion.id, held.Chunk.SessionID))); err != nil {
					t.Fatal(err)
				}
				f.wantRefused(ctx, answer.write(ctx, f, held, answer.result))
				if err := answer.write(ctx, f, held, answer.result); !errors.Is(err, session.ErrLease) && !errors.Is(err, errNothingReplayed) {
					t.Fatalf("the same answer again = %v", err)
				}
				f.wantRefused(ctx, nil)
				if got := inferredRefusals(t, registry); (got == string(answer.route)+" paid=true 1") != (how == "found by a publication") {
					t.Fatalf("refusals of an inferred deletion: %q", got)
				}
				if !deletion.kept {
					f.cleaned(ctx)
				}
			})
		}
	}
}

func (f *handoverFixture) set(ctx context.Context, fields string) error {
	_, err := f.pool.Exec(ctx, "UPDATE sessions SET "+fields)
	return err
}

func fencedNotice(ctx context.Context, f *handoverFixture, id string) error {
	if err := f.privacy.EnqueueConversation(ctx, "owner", id); err != nil {
		return err
	}
	_, err := f.privacy.Purge(ctx, eraseAll)
	return err
}

// Both orders of an answer and a deletion that meet: the second writer waits for the first one's commit. Either the text
// was there before the deletion, whose cleanup erases it, or the answer sees the deletion and writes none.
func TestAnAnswerAndADeletionTakeTurns(t *testing.T) {
	pause := func(f *handoverFixture, event string) {
		f.exec(`CREATE FUNCTION pause() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN PERFORM pg_advisory_xact_lock(7); RETURN NULL; END';
			CREATE TRIGGER pause AFTER ` + event + ` FOR EACH STATEMENT EXECUTE FUNCTION pause()`)
	}
	for name, answer := range paidAnswers() {
		for _, order := range []string{"the answer first", "the notice first", "a publication first", "the answer first, deleted by its own id"} {
			t.Run(name+", "+order, func(t *testing.T) {
				f := newHandoverFixture(t)
				ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
				defer cancel()
				held := f.grantPaid(ctx, answer)
				if err := f.set(ctx, "conversation_id='card'"); err != nil {
					t.Fatal(err)
				}
				first, event := func() error { return answer.write(ctx, f, held, answer.result) }, "UPDATE ON session_chunks"
				id, answered := "card", strings.HasPrefix(order, "the answer first")
				if order == "the answer first, deleted by its own id" {
					id = held.Chunk.SessionID // Its card stays, so this deletion erases nothing.
				}
				second := func() error { return f.privacy.EnqueueConversation(ctx, "owner", id) }
				if !answered {
					first, second, event = second, first, "INSERT ON session_privacy_purges"
				}
				if order == "a publication first" {
					first = func() error { return f.set(ctx, "deleted_at=now()") }
				}
				pause(f, event)
				resume := f.hold(ctx, "SELECT pg_advisory_xact_lock(7)")
				one, two := make(chan error, 1), make(chan error, 1)
				go func() { one <- first() }()
				f.lockWaits(ctx, 1)
				if answer.passes && !answered {
					if err := second(); !errors.Is(err, errNothingReplayed) {
						t.Fatalf("a replay did not pass over the busy recording: %v", err)
					}
					two <- nil
				} else {
					go func() { two <- second() }()
					f.lockWaits(ctx, 2)
				}
				resume()
				if err := <-one; err != nil {
					t.Fatal(err)
				}
				err := <-two
				if answered {
					if err != nil {
						t.Fatal(err)
					}
					f.holds(ctx, "SELECT state<>'failed' AND reservation IS NOT NULL FROM session_chunks", "the first answer was refused")
				} else {
					if answer.passes {
						err = second()
					}
					f.wantRefused(ctx, err)
				}
				if id == "card" {
					f.cleaned(ctx)
				}
			})
		}
	}
}

// Many replays and a deletion at the same time: one of the two orders, whoever comes first, and never both.
func TestReplaysRacingADeletionNeverLeaveItsText(t *testing.T) {
	answer := paidAnswers()["a replay"]
	f := newHandoverFixture(t)
	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
	defer cancel()
	for round := range 40 {
		held := f.grantPaid(ctx, answer)
		if err := f.set(ctx, "conversation_id='card'"); err != nil {
			t.Fatal(err)
		}
		done := make(chan error, 5)
		for i := range cap(done) {
			go func() {
				if i == round%cap(done) {
					done <- f.privacy.EnqueueConversation(ctx, "owner", "card")
				} else if err := answer.write(ctx, f, held, answer.result); !errors.Is(err, errNothingReplayed) {
					done <- err
				} else {
					done <- nil
				}
			}()
		}
		for range cap(done) {
			if err := <-done; err != nil {
				t.Fatal(err)
			}
		}
		if err := answer.write(ctx, f, held, answer.result); err != nil && !errors.Is(err, errNothingReplayed) {
			t.Fatal(err)
		}
		f.holds(ctx, `SELECT CASE WHEN c.state='complete' THEN s.revision=1 AND u.paid_calls=1 ELSE c.state='failed' AND c.result IS NULL AND s.revision=0 AND u IS NULL END
			FROM session_chunks c JOIN sessions s USING(uid,session_id) LEFT JOIN owner_usage u USING(uid)`, "the recording is between the two orders")
		f.cleaned(ctx)
		f.exec("DELETE FROM session_privacy_purges; DELETE FROM owner_usage")
	}
}

// The deletion commits between the check of the reply and its write.
func TestAReplyAllowedJustBeforeADeletionIsDropped(t *testing.T) {
	for _, route := range []session.Route{session.Soniox, session.Modulate} {
		t.Run(string(route), func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admitVendor(route)
			f.exec("UPDATE sessions SET conversation_id='card'")
			sent := false
			f.gpu.store.ReadDeletion = func(ctx context.Context, _ docstore.Live, _ []docstore.DeletionBinding) (bool, error) {
				if sent {
					return false, f.privacy.EnqueueConversation(ctx, "owner", "card")
				}
				return false, nil
			}
			v := &deletingVendor{send: func() {
				sent = true
				f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"/transcriptions/one"}'`)
			}}
			for range 5 { // On a busy machine the check before the send can take too long, and then nothing is sent.
				if sent {
					break
				}
				f.exec("UPDATE session_chunks SET ready_at=now()")
				held, err := f.gpu.claimVendor(t.Context(), route)
				if err != nil || len(held) != 1 {
					t.Fatal("claim", err)
				}
				if err = f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), held[0], v); err != nil {
					t.Fatal(err)
				}
			}
			f.wantRefused(t.Context(), nil)
			if !v.released {
				t.Fatal("the vendor keeps its copy of a deleted recording")
			}
			f.cleaned(t.Context())
		})
	}
}

// A GPU worker reports words for a recording that was deleted while it worked. It hears that its work is done, and its
// result object goes. The audio stays for the deletion, which knows about a legal hold.
func TestAGPUReportForADeletedRecordingLeavesNoResult(t *testing.T) {
	k := newKeptAudio(t, true)
	k.reportGPU(rules.ComputeReplay, func() {
		k.exec("UPDATE sessions SET conversation_id='card'")
		if err := k.privacy.EnqueueConversation(t.Context(), "owner", "card"); err != nil {
			t.Fatal(err)
		}
	})
	k.wantRefused(t.Context(), nil)
	if got := k.bucket.names(); got != k.prefix+"audio" {
		t.Fatalf("objects after the report: %q", got)
	}
	k.cleaned(t.Context())
}

// The time of a pass ends while its reply cannot be written. Nobody knows what the row says, so the vendor's copy stays
// for a resume. When the recording is deleted meanwhile, nothing resumes it and the staging sweep removes it.
func TestAnUnwrittenReplyLeavesItsVendorCopyToTheSweep(t *testing.T) {
	const job = "/transcriptions/9a1f7c1e-2f0b-4c57-9f0d-0c6f3b1a2d3e"
	f := newHandoverFixture(t)
	f.admitVendor(session.Soniox)
	f.exec("UPDATE sessions SET conversation_id='card'")
	held, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	if err != nil || len(held) != 1 {
		t.Fatal("claim", err)
	}
	var free func()
	v := &deletingVendor{send: func() {
		if stageErr := f.gpu.store.RecordSonioxStaging(t.Context(), job); stageErr != nil {
			t.Error(stageErr)
		}
		f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"` + job + `"}'`)
		free = f.hold(t.Context(), "SELECT FROM sessions FOR NO KEY UPDATE")
	}}
	pass, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	if err = f.gpu.executeVendor(t.Context(), pass, pass, held[0], v); !errors.Is(err, context.DeadlineExceeded) || v.released {
		t.Fatalf("pass = %v, vendor copy removed = %t", err, v.released)
	}
	f.holds(t.Context(), "SELECT state='reserved' AND result IS NULL AND metadata ? 'vendor_job' FROM session_chunks", "the row does not name the job")
	free()
	if err = f.privacy.EnqueueConversation(t.Context(), "owner", "card"); err != nil {
		t.Fatal(err)
	}
	f.expire()
	if f.want(session.Failed, session.Soniox); f.vendor(session.Soniox, &countingVendor{}) || f.vendor(session.Modulate, &countingVendor{}) {
		t.Fatal("a deleted recording was sent again")
	}
	f.cleaned(t.Context())
	f.exec("UPDATE soniox_staging SET retry_at=now()")
	if due, err := f.gpu.store.DueSonioxStaging(t.Context(), 20); err != nil || len(due) != 1 || due[0] != job {
		t.Fatalf("the sweep removes %v: %v", due, err)
	}
}

// Deleting the account ends its open calls under the chunk's own lock, so a later answer finds no grant.
func TestAnAnswerAfterAnAccountDeletionFindsNoGrant(t *testing.T) {
	for name, answer := range paidAnswers() {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			held := f.grantPaid(t.Context(), answer)
			if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1, 0).UTC(), Refused: true, Deleting: true}); err != nil {
				t.Fatal(err)
			}
			if err := answer.write(t.Context(), f, held, answer.result); !errors.Is(err, session.ErrLease) && !errors.Is(err, errNothingReplayed) {
				t.Fatalf("answer = %v", err)
			}
			f.holds(t.Context(), `SELECT c.result IS NULL AND c.state='failed' AND s.revision=0 AND NOT EXISTS (SELECT FROM owner_usage)
				FROM session_chunks c JOIN sessions s USING(uid,session_id)`, "the answer of a deleted account was kept")
		})
	}
}
