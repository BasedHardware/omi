package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const returnFile = "../../internal/adapters/sessionstore/inferred_deletion_return.sql"

// giveBack runs the operator's own file, as its header says.
func giveBack(ctx context.Context, pool *pgxpool.Pool, uid, card string) error {
	file, err := os.ReadFile(returnFile)
	if err != nil {
		return err
	}
	return pgx.BeginFunc(ctx, pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT set_config('omi.uid',$1,true),set_config('omi.conversation',$2,true)", uid, card); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, string(file))
		return err
	})
}

// missingCard publishes as if the card could not be found, which is what marks a recording deleted without a notice.
type missingCard struct{ batchconv.SessionWriter }

func (missingCard) Flush(context.Context, queue.Admitting, session.Session, []session.Chunk) error {
	return session.ErrDeleted
}

// inferredRefusals reads the counter by route and paid, zero values left out.
func inferredRefusals(t *testing.T, registry *prometheus.Registry) string {
	t.Helper()
	families, err := registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, family := range families {
		if family.GetName() != "omi_session_inferred_deletion_refusals_total" {
			continue
		}
		if len(family.GetMetric()) != 6 {
			t.Fatalf("%d series, want one for each route and payment from the start", len(family.GetMetric()))
		}
		for _, m := range family.GetMetric() {
			if m.GetCounter().GetValue() == 0 {
				continue
			}
			values := make(map[string]string)
			for _, label := range m.GetLabel() {
				values[label.GetName()] = label.GetValue()
			}
			out = append(out, fmt.Sprintf("%s paid=%s %v", values["route"], values["paid"], m.GetCounter().GetValue()))
		}
	}
	slices.Sort(out)
	return strings.Join(out, ", ")
}

func countInferred(t *testing.T, store *sessionstore.Store) *prometheus.Registry {
	t.Helper()
	registry := prometheus.NewRegistry()
	if err := store.RegisterInferredDeletions(registry); err != nil {
		t.Fatal(err)
	}
	return registry
}

// money is everything the owner is charged by, with the words of the card.
func (f *recordFixture) money() string {
	f.t.Helper()
	var rows string
	if err := f.pool.QueryRow(f.t.Context(), `SELECT concat_ws(E'\n',
		(SELECT concat('usage ',speech_seconds,' ',paid_calls) FROM owner_usage),
		(SELECT string_agg(concat(request_key,' ',seconds),', ' ORDER BY request_key COLLATE "C") FROM session_audio_reservations),
		(SELECT string_agg(concat(capture_start_s,' ',state,' ',speech_seconds,' ',paid,' ',metadata),E'\n' ORDER BY capture_start_s) FROM session_chunks),
		(SELECT concat('published ',revision=flushed,' ',revision,' deleted ',deleted_at IS NOT NULL) FROM sessions))`).Scan(&rows); err != nil {
		f.t.Fatal(err)
	}
	return rows + "\nwords " + strings.Join(f.texts(f.conversation(f.sid)), "|")
}

// lateRecording has one published piece and three late ones: one with words, one that a paid call is out for and one that
// waits. The month reserved ten seconds for each of the last two.
func lateRecording(t *testing.T) (f *recordFixture, answer func() (bool, error)) {
	t.Helper()
	f, wire := closedUpload(t, true)
	late := func() {
		wire.Chunks[0].Capture += 7
		if code := f.post(f.uid, wire); code != http.StatusOK {
			t.Fatalf("admit: %d", code)
		}
	}
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	late()
	f.settle()
	late()
	leases, err := f.store.Claim(t.Context(), session.GPU, 4, 400, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	held := leases[0]
	f.scope(func(a queue.Admitting) error {
		_, authErr := f.store.Authorize(t.Context(), a, held.Chunk.Key, held.Reservation())
		return authErr
	})
	late()
	if _, err := f.pool.Exec(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"free_period":"2026-12","free_reserved":10}' WHERE state<>'complete'`); err != nil {
		t.Fatal(err)
	}
	if _, err := f.pool.Exec(t.Context(), `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES ($1,'monthly:2026-12','2026-12','processing',20)`, f.uid); err != nil {
		t.Fatal(err)
	}
	return f, func() (changed bool, err error) {
		f.scope(func(a queue.Admitting) error {
			changed, err = f.store.Settle(t.Context(), a, held.Chunk.Key, held.Reservation(),
				session.Result{Payload: batchWords(t), SpeechSeconds: 3.5, Paid: true})
			return nil
		})
		return changed, err
	}
}

// The recording ends as if nobody had ever marked it: the same words, usage and reserved seconds.
func TestAReturnedRecordingEndsAsIfItWasNeverMarked(t *testing.T) {
	finish := func(f *recordFixture) string {
		f.t.Helper()
		f.settle()
		if err := f.publishExternal(f.runtime.writer); err != nil {
			f.t.Fatal(err)
		}
		return f.money()
	}
	var want string
	t.Run("never marked", func(t *testing.T) {
		f, answer := lateRecording(t)
		if changed, err := answer(); err != nil || !changed {
			t.Fatalf("answer: %t %v", changed, err)
		}
		want = finish(f)
		if strings.Count(want, "Batch words.") != 4 || !strings.Contains(want, "usage 14 4") {
			t.Fatalf("four pieces, four paid calls:\n%s", want)
		}
	})
	t.Run("marked and returned", func(t *testing.T) {
		f, answer := lateRecording(t)
		registry := countInferred(t, f.store)
		if err := f.publishExternal(missingCard{f.runtime.writer}); err != nil {
			t.Fatal(err)
		}
		if changed, err := answer(); err != nil || changed {
			t.Fatalf("the reply of a marked recording was kept: %t %v", changed, err)
		}
		if got := inferredRefusals(t, registry); got != "gpu paid=true 1" {
			t.Fatalf("refusals counted: %q", got)
		}
		// The month was corrected for one of the two closed pieces before the return.
		if _, err := f.pool.Exec(t.Context(), `WITH one AS (UPDATE session_chunks SET metadata=metadata||'{"free_settled":true}' WHERE state='failed' AND NOT paid RETURNING 1)
			UPDATE session_audio_reservations SET seconds=seconds-10*(SELECT count(*) FROM one) WHERE request_key='monthly:2026-12'`); err != nil {
			t.Fatal(err)
		}
		f.passes(1)
		if n := f.count("SELECT count(*) FROM session_chunks WHERE state='failed'"); n != 2 {
			t.Fatalf("%d pieces closed, want 2", n)
		}
		if n := f.count("SELECT count(*) FROM session_audio_reservations WHERE request_key='monthly:2026-12' AND seconds=10"); n != 1 {
			t.Fatal("the month did not get the seconds of one piece back")
		}
		if err := giveBack(t.Context(), f.pool, f.uid, f.sid); err != nil {
			t.Fatal(err)
		}
		if f.purges() != 0 {
			t.Fatal("the deletion is still there")
		}
		if err := giveBack(t.Context(), f.pool, f.uid, f.sid); err == nil {
			t.Fatal("a second return found something")
		}
		if got := finish(f); got != want {
			t.Fatalf("after the return:\n%s\nnever marked:\n%s", got, want)
		}
		if got := inferredRefusals(t, registry); got != "gpu paid=true 1" {
			t.Fatalf("refusals counted after the return: %q", got)
		}
	})
}

// A card that its owner deletes after the return is deleted as ever.
func TestAReturnedRecordingCanStillBeDeleted(t *testing.T) {
	f, _ := lateRecording(t)
	if err := f.publishExternal(missingCard{f.runtime.writer}); err != nil {
		t.Fatal(err)
	}
	f.passes(1)
	if err := giveBack(t.Context(), f.pool, f.uid, f.sid); err != nil {
		t.Fatal(err)
	}
	f.writeTombstone(f.sid)
	f.removeConversation(f.sid)
	if err := f.privacy.EnqueueConversation(t.Context(), f.uid, f.sid); err != nil {
		t.Fatal(err)
	}
	f.passes(2)
	f.checkErased(f.sid)
}

// everything is each row that the file could change.
func everything(t *testing.T, pool *pgxpool.Pool) string {
	t.Helper()
	var rows string
	if err := pool.QueryRow(t.Context(), `SELECT concat_ws(E'\n',(SELECT jsonb_agg(c ORDER BY chunk_key) FROM session_chunks c),(SELECT jsonb_agg(s ORDER BY session_id) FROM sessions s),
		(SELECT jsonb_agg(p ORDER BY conversation_id) FROM session_privacy_purges p),(SELECT jsonb_agg(u) FROM owner_usage u),(SELECT jsonb_agg(r) FROM session_audio_reservations r))`).Scan(&rows); err != nil {
		t.Fatal(err)
	}
	return rows
}

func TestAReturnRefusesEveryOtherDeletion(t *testing.T) {
	const alive = "UPDATE session_privacy_purges SET wait_reason='restore',retry_at=now()+interval '1 hour'"
	notice := func(f *handoverFixture, n sessionprivacy.Notice) error {
		n.UID, n.Revision = "owner", time.Unix(1, 0).UTC()
		return f.privacy.Apply(f.t.Context(), n)
	}
	for name, tc := range map[string]struct {
		change func(f *handoverFixture) error
		want   string
	}{
		"nothing else": {func(*handoverFixture) error { return nil }, ""},
		"a deletion notice": {func(f *handoverFixture) error {
			return f.privacy.EnqueueConversation(f.t.Context(), "owner", "card")
		}, "no inferred deletion"},
		"a notice on a card that is alive": {func(f *handoverFixture) error {
			return errors.Join(f.privacy.EnqueueConversation(f.t.Context(), "owner", "card"), f.sql(alive))
		}, "no inferred deletion"},
		"a card nobody checked": {func(f *handoverFixture) error { return f.sql("UPDATE session_privacy_purges SET wait_reason=NULL") }, "no inferred deletion"},
		"a check that failed": {func(f *handoverFixture) error {
			return f.sql("UPDATE session_privacy_purges SET wait_reason='unknown'")
		}, "no inferred deletion"},
		"a check that is overdue": {func(f *handoverFixture) error { return f.sql("UPDATE session_privacy_purges SET retry_at=now()") }, "no inferred deletion"},
		"a confirmed deletion":    {func(f *handoverFixture) error { return f.sql("UPDATE session_privacy_purges SET fenced_at=now()") }, "no inferred deletion"},
		"a finished deletion":     {func(f *handoverFixture) error { return f.sql("UPDATE session_privacy_purges SET finished_at=now()") }, "no inferred deletion"},
		"a deletion of the recording": {func(f *handoverFixture) error {
			return f.sql(`INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions`)
		}, "another deletion"},
		"a deletion of its live card": {func(f *handoverFixture) error {
			return f.sql(`UPDATE sessions SET target_conversation_id='live'; INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','live')`)
		}, "another deletion"},
		"a finished account deletion": {func(f *handoverFixture) error {
			return f.sql(`UPDATE sessions SET target_conversation_id='live'; INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at) VALUES ('owner','',now(),now())`)
		}, "another deletion"},
		"cloud sync off":      {func(f *handoverFixture) error { return notice(f, sessionprivacy.Notice{PurgeStaging: true}) }, "cloud sync off"},
		"an account deletion": {func(f *handoverFixture) error { return notice(f, sessionprivacy.Notice{Refused: true, Deleting: true}) }, "cloud sync off"},
		"a retention block": {func(f *handoverFixture) error {
			return f.sql(`INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ('owner','card',true)`)
		}, "retention blocks"},
		"a handback to Python": {func(f *handoverFixture) error {
			return f.sql(`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1)`)
		}, "handed back"},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admitVendor(session.Modulate)
			f.exec("UPDATE sessions SET conversation_id='card'")
			f.exec("UPDATE sessions SET deleted_at=clock_timestamp()")
			f.exec("UPDATE session_chunks SET state='failed',settled_at=clock_timestamp()")
			f.exec(alive)
			if err := tc.change(f); err != nil {
				t.Fatal(err)
			}
			before := everything(t, f.pool)
			err := giveBack(t.Context(), f.pool, "owner", "card")
			if tc.want == "" {
				if err != nil {
					t.Fatal(err)
				}
				f.want(session.Pending, session.Modulate)
				return
			}
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("return = %v, want %q", err, tc.want)
			}
			if after := everything(t, f.pool); after != before {
				t.Fatalf("a refused return changed\n%s\nto\n%s", before, after)
			}
		})
	}
}

func (f *handoverFixture) sql(query string) error {
	_, err := f.pool.Exec(f.t.Context(), query)
	return err
}

// Only what the mark closed comes back, and each piece in the state it had.
func TestAReturnTakesOnlyWhatTheMarkClosed(t *testing.T) {
	const closed = "state='failed',settled_at=clock_timestamp()"
	for name, tc := range map[string]struct {
		before, after string // before the mark, and after it
		want          string
	}{
		"held for minutes": {"ready_at='infinity',allowance_deadline=now()+interval '1 day'", closed,
			"state='pending' AND ready_at='infinity' AND allowance_deadline>now()"},
		"failed before": {closed, "speech_seconds=0", "state='failed' AND settled_at IS NOT NULL"},
		"failed for good in between": {"route='modulate'", closed + `,reservation='token',reserved_at=now(),authorized_at=now(),paid=true,metadata=metadata||'{"failure_reason":"unresolved"}'`,
			"state='pending' AND NOT paid AND authorized_at IS NULL AND NOT metadata ? 'failure_reason'"},
		"waiting a day for its last try": {`route='modulate',metadata=metadata||'{"vendor_resend":"error"}'`, closed + `,ready_at=now()+interval '1 day',metadata=metadata||'{"second_error_due":true}'`,
			"state='pending' AND ready_at<=now() AND NOT metadata ? 'second_error_due'"},
		"audio gone":      {"attempts=0", closed + ",object_uri=NULL,object_generation=NULL", "state='failed'"},
		"audio leaving":   {"attempts=0", closed + ",staging_purge_at=now()", "state='failed'"},
		"journal audio":   {`metadata=metadata||'{"journal_content":"one"}'`, closed, "state='failed'"},
		"complete":        {"state='complete',settled_at=now()", "speech_seconds=0", "state='complete'"},
		"a job to resume": {`route='soniox',metadata=metadata||'{"vendor_job":"/transcriptions/9a1f7c1e-2f0b-4c57-9f0d-0c6f3b1a2d3e"}'`, closed, "state='pending' AND metadata ? 'vendor_job'"},
		"a job that goes": {`route='soniox',metadata=metadata||'{"vendor_job":"/transcriptions/1b1f7c1e-2f0b-4c57-9f0d-0c6f3b1a2d3e"}'`, closed, "state='pending' AND NOT metadata ? 'vendor_job'"},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admit()
			f.exec("INSERT INTO soniox_staging(path,retry_at) VALUES ('/transcriptions/9a1f7c1e-2f0b-4c57-9f0d-0c6f3b1a2d3e',now()+interval '1 hour'),('/transcriptions/1b1f7c1e-2f0b-4c57-9f0d-0c6f3b1a2d3e',now()+interval '1 minute')")
			f.exec("UPDATE sessions SET conversation_id='card'")
			f.exec("UPDATE session_chunks SET " + tc.before)
			f.exec("UPDATE sessions SET deleted_at=clock_timestamp()")
			f.exec("UPDATE session_chunks SET " + tc.after)
			f.exec("UPDATE session_privacy_purges SET wait_reason='restore',retry_at=now()+interval '1 hour'")
			if err := giveBack(t.Context(), f.pool, "owner", "card"); err != nil {
				t.Fatal(err)
			}
			f.holds(t.Context(), "SELECT "+tc.want+" AND (SELECT deleted_at IS NULL FROM sessions) FROM session_chunks", "wrong piece returned")
		})
	}
}

// A return meets a notice of the owner, the cleanup and late answers. Whatever the order, the notice wins.
func TestAReturnThatMeetsANoticeLeavesTheDeletion(t *testing.T) {
	answer := paidAnswers()["a saved reply"]
	f := newHandoverFixture(t)
	ctx, cancel := context.WithTimeout(t.Context(), 60*time.Second)
	defer cancel()
	returned := 0
	for round := range 40 {
		held := f.grantPaid(ctx, answer)
		if err := errors.Join(f.set(ctx, "conversation_id='card'"), f.set(ctx, "deleted_at=clock_timestamp()")); err != nil {
			t.Fatal(err)
		}
		f.exec("UPDATE session_privacy_purges SET wait_reason='restore',retry_at=now()+interval '1 hour'")
		done := make(chan error, 4)
		for i, work := range []func() error{
			func() error {
				err := giveBack(ctx, f.pool, "owner", "card")
				if pgErr, ok := errors.AsType[*pgconn.PgError](err); ok && pgErr.Code == "P0001" {
					return nil // Refused, because the notice came first.
				}
				if err == nil {
					returned++
				}
				return err
			},
			func() error { return f.privacy.EnqueueConversation(ctx, "owner", "card") },
			func() error {
				if err := answer.write(ctx, f, held, answer.result); !errors.Is(err, session.ErrLease) {
					return err
				}
				return nil
			},
			func() error { _, err := f.privacy.Purge(ctx, eraseAll); return err },
		} {
			go func() {
				time.Sleep(time.Duration((round+i*3)%8) * time.Millisecond)
				done <- work()
			}()
		}
		for range cap(done) {
			if err := <-done; err != nil {
				t.Fatal(err)
			}
		}
		f.exec("UPDATE session_privacy_purges SET retry_at=now()")
		f.cleaned(ctx)
		f.exec("DELETE FROM session_privacy_purges; DELETE FROM owner_usage")
	}
	if returned == 0 || returned == 40 {
		t.Logf("one order only: %d of 40 returned", returned)
	}
}

// The cleanup takes its row first and the recording second, so a return that did not wait for it could close a circle.
func TestAReturnWaitsForACleanupThatRuns(t *testing.T) {
	f := newHandoverFixture(t)
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	f.admit()
	if err := errors.Join(f.set(ctx, "conversation_id='card'"), f.set(ctx, "deleted_at=clock_timestamp()")); err != nil {
		t.Fatal(err)
	}
	f.exec("UPDATE session_privacy_purges SET wait_reason='restore',retry_at=now()+interval '1 hour'")
	free := f.hold(ctx, "SELECT pg_advisory_xact_lock(hashtextextended('owner',118734921))")
	done := make(chan error, 1)
	go func() { done <- giveBack(ctx, f.pool, "owner", "card") }()
	f.lockWaits(ctx, 1)
	f.holds(ctx, "SELECT count(*)=1 FROM (SELECT FROM sessions FOR UPDATE SKIP LOCKED) free", "a waiting return holds the recording")
	free()
	if err := <-done; err != nil {
		t.Fatal(err)
	}
}

// Every refusal before, during and after a vendor's call counts when only a missing card speaks for the deletion.
func TestOnlyAnInferredDeletionIsCounted(t *testing.T) {
	inferred := func(f *handoverFixture) { f.exec("UPDATE sessions SET deleted_at=clock_timestamp()") }
	for name, tc := range map[string]struct {
		early  bool // before the grant
		delete func(f *handoverFixture)
		want   string
	}{
		"before the call":     {true, inferred, "modulate paid=false 1"},
		"after the reply":     {false, inferred, "modulate paid=true 1"},
		"with a notice since": {false, func(f *handoverFixture) { inferred(f); f.notice("card") }, ""},
		"confirmed since":     {false, func(f *handoverFixture) { inferred(f); f.exec("UPDATE session_privacy_purges SET fenced_at=now()") }, ""},
		"no purge row":        {false, func(f *handoverFixture) { inferred(f); f.exec("DELETE FROM session_privacy_purges") }, ""},
		"a notice alone":      {false, func(f *handoverFixture) { f.notice("card") }, ""},
		"an owner's deletion": {false, func(f *handoverFixture) {
			inferred(f)
			f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','')")
		}, ""},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admitVendor(session.Modulate)
			f.exec("UPDATE sessions SET conversation_id='card'")
			registry := countInferred(t, f.gpu.store)
			sent := false
			v := &deletingVendor{send: func() { sent = true; tc.delete(f) }}
			for range 5 { // On a busy machine the check before the send can take too long, and then nothing is sent.
				f.exec("UPDATE session_chunks SET ready_at=now()")
				held, err := f.gpu.claimVendor(t.Context(), session.Modulate)
				if err != nil || len(held) != 1 {
					t.Fatal("claim", err)
				}
				if tc.early {
					sent = true
					tc.delete(f)
				}
				if err = f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), held[0], v); err != nil {
					t.Fatal(err)
				}
				if sent {
					break
				}
			}
			f.want(session.Failed, session.Modulate)
			if got := inferredRefusals(t, registry); got != tc.want {
				t.Fatalf("counted %q, want %q", got, tc.want)
			}
		})
	}
}

func (f *handoverFixture) notice(card string) {
	f.t.Helper()
	if err := f.privacy.EnqueueConversation(f.t.Context(), "owner", card); err != nil {
		f.t.Fatal(err)
	}
}
