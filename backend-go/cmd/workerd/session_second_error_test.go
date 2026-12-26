package main

import (
	"context"
	"errors"
	"maps"
	"syscall"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type vendorFault struct{ err error }

func (v vendorFault) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	return speech.Transcript{}, v.err
}

func (f *handoverFixture) retryDue() {
	f.t.Helper()
	ctx := f.t.Context()
	l := &leader{dsn: f.pool.Config().ConnString(), secondError: true}
	defer l.Close(ctx)
	if !l.Acquire(ctx) {
		f.t.Fatal("no second error leader")
	}
	if err := f.gpu.store.RetrySecondErrors(ctx, l.conn); err != nil {
		f.t.Fatal(err)
	}
}

func (f *handoverFixture) dueNow() {
	f.t.Helper()
	f.recoverable()
	f.exec("UPDATE sessions SET conversation_id='shown',revision=1,flushed=1,summary_at=now()")
	f.exec("UPDATE session_chunks SET ready_at=now()-interval '1 second'")
}

func (f *handoverFixture) scheduled(want bool) {
	f.t.Helper()
	var due bool
	if err := f.pool.QueryRow(f.t.Context(), `SELECT COALESCE(metadata ? 'second_error_due',false)
 AND state='failed' AND abs(extract(epoch FROM ready_at-settled_at)-86400)<2 FROM session_chunks`).Scan(&due); err != nil || due != want {
		f.t.Fatalf("scheduled %t, want %t: %v", due, want, err)
	}
}

func twoErrors(t *testing.T) *handoverFixture {
	t.Helper()
	f := newHandoverFixture(t)
	f.gpu.store.SecondError = true
	f.admitVendor(session.Modulate)
	f.fail(session.Modulate, vendorFault{context.DeadlineExceeded})
	f.fail(session.Soniox, vendorFault{syscall.ECONNREFUSED})
	f.scheduled(true)
	f.dueNow()
	return f
}

func TestSecondErrorEligibility(t *testing.T) {
	timeout, connection := vendorFault{context.DeadlineExceeded}, vendorFault{syscall.ECONNREFUSED}
	for _, order := range [][2]session.Route{{session.Modulate, session.Soniox}, {session.Soniox, session.Modulate}} {
		first, second := order[0], order[1]
		for name, tc := range map[string]struct {
			a, b sessionVendor
			want bool
		}{
			"errors": {timeout, connection, true}, "reverse": {connection, timeout, true},
			"first empty": {&countingVendor{}, timeout, false}, "second empty": {timeout, &countingVendor{}, false},
			"first refused": {&speech.Modulate{}, timeout, false}, "second refused": {timeout, &speech.Modulate{}, false},
			"lost second": {connection, nil, true}, "lost first": {nil, timeout, true}, "lost both": {nil, nil, true},
			"empty then lost": {&countingVendor{}, nil, false},
		} {
			t.Run(string(first)+"/"+name, func(t *testing.T) {
				f := newHandoverFixture(t)
				f.gpu.store.SecondError = true
				f.admitVendor(first)
				for i, v := range []sessionVendor{tc.a, tc.b} {
					if v == nil {
						f.loseVendor(order[i])
						f.expire()
					} else {
						f.fail(order[i], v)
					}
				}
				f.scheduled(tc.want)
				f.retryDue()
				f.want(session.Failed, second)
				f.dueNow()
				f.retryDue()
				if tc.want {
					f.want(session.Pending, first)
				} else {
					f.want(session.Failed, second)
				}
			})
		}
	}
}

func TestSecondErrorFinalOutcomes(t *testing.T) {
	for _, outcome := range []string{"words", "no_words", "failed_again", "expiry", "job_pending"} {
		t.Run(outcome, func(t *testing.T) {
			f := twoErrors(t)
			reg := prometheus.NewRegistry()
			f.gpu.store.RegisterFinalTry(reg)
			f.admit()
			f.want(session.Failed, session.Soniox)
			f.reopen(20)
			f.want(session.Failed, session.Soniox)
			f.retryDue()
			f.retryDue()
			f.admit()
			f.want(session.Pending, session.Modulate)
			want := outcome
			switch outcome {
			case "words":
				f.vendor(session.Modulate, &countingVendor{words: heardWords()})
				f.wantPaidCalls(1)
			case "no_words":
				f.fail(session.Modulate, &countingVendor{})
			case "expiry":
				f.loseVendor(session.Modulate)
				f.expire()
				want = "failed_again"
			case "job_pending":
				f.fail(session.Modulate, vendorFault{speech.ErrJobPending})
				want = "failed_again"
			default:
				f.fail(session.Modulate, vendorFault{context.DeadlineExceeded})
			}
			f.expire()
			f.admit()
			f.retryDue()
			f.reopen(20)
			if outcome == "words" {
				f.want(session.Complete, session.Modulate)
			} else {
				f.want(session.Failed, session.Modulate)
			}
			for _, r := range []session.Route{session.Modulate, session.Soniox, session.GPU} {
				if f.vendor(r, &countingVendor{}) {
					t.Fatal("fourth send")
				}
			}
			got := map[string]float64{}
			families, err := reg.Gather()
			if err != nil {
				t.Fatal(err)
			}
			for _, family := range families {
				for _, m := range family.Metric {
					if n := m.GetCounter().GetValue(); n > 0 {
						key := family.GetName()
						if len(m.Label) > 0 {
							key = m.Label[0].GetValue()
						}
						got[key] = n
					}
				}
			}
			if !maps.Equal(got, map[string]float64{"omi_go_batch_extra_try_total": 1, want: 1}) {
				t.Fatalf("counters %v", got)
			}
		})
	}
}

func TestSecondErrorLiveFences(t *testing.T) {
	for _, after := range []bool{false, true} {
		for name, apply := range map[string]func(*handoverFixture){
			"deleted": func(f *handoverFixture) { f.card("shown", map[string]any{"deleted": true}) },
			"owner":   func(f *handoverFixture) { f.db.Mark(f.t, "owner", map[string]any{"wipe_status": "pending"}) },
			"storage": func(f *handoverFixture) {
				if _, err := f.db.Raw.Doc("users/owner").Set(f.t.Context(), map[string]any{"private_cloud_sync_enabled": false}); err != nil {
					f.t.Fatal(err)
				}
			},
			"hold": func(f *handoverFixture) {
				if _, err := f.db.Raw.Doc("legal_holds/owner").Set(f.t.Context(), map[string]any{"schema_version": "legal_hold.v1", "issuer": "admin", "active": true}); err != nil {
					f.t.Fatal(err)
				}
			},
			"seal": func(f *handoverFixture) {
				f.exec("INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1)")
			},
			"expired": func(f *handoverFixture) { f.exec("UPDATE session_chunks SET received_at=now()-interval '15 days'") },
			"gone":    func(f *handoverFixture) { f.gpu.store.Copies = goneCopy{}; f.gone.Store(true) },
			"off":     func(f *handoverFixture) { f.gpu.store.SecondError = false },
		} {
			if after {
				name += "/before-send"
			}
			t.Run(name, func(t *testing.T) {
				f := twoErrors(t)
				if after {
					f.retryDue()
					f.want(session.Pending, session.Modulate)
				}
				apply(f)
				f.retryDue()
				if !after {
					f.want(session.Failed, session.Soniox)
					return
				}
				v := &countingVendor{words: heardWords()}
				leases, err := f.gpu.claimVendor(t.Context(), session.Modulate)
				if err != nil || len(leases) != 1 {
					t.Fatalf("claim %v %v", leases, err)
				}
				ctx := t.Context()
				err = f.gpu.executeVendor(ctx, ctx, ctx, leases[0], v)
				if err != nil && (name != "gone/before-send" || !errors.Is(err, session.ErrCopyGone)) {
					t.Fatal(err)
				}
				if v.sends != 0 {
					t.Fatal("sent past fence")
				}
				if name == "gone/before-send" {
					f.admit()
					f.want(session.Failed, session.Modulate)
				}
			})
		}
	}
}

// A conversation may be unfinished a day after the piece failed. The extra try waits until
// a finished one covers the piece.
func TestSecondErrorWaitsForAFinishedConversation(t *testing.T) {
	for name, unfinished := range map[string]func(*handoverFixture){
		"live recording":  func(f *handoverFixture) { f.card("shown", map[string]any{"recording": true}) },
		"not published":   func(f *handoverFixture) { f.exec("UPDATE sessions SET conversation_id=NULL") },
		"notes still due": func(f *handoverFixture) { f.exec("UPDATE sessions SET summary_at=NULL") },
	} {
		t.Run(name, func(t *testing.T) {
			f := twoErrors(t)
			unfinished(f)
			f.retryDue()
			f.want(session.Failed, session.Soniox)
			var waits bool
			if err := f.pool.QueryRow(t.Context(), `SELECT metadata ? 'second_error_due'
 AND ready_at BETWEEN now()+interval '59 minutes' AND now()+interval '1 hour' FROM session_chunks`).Scan(&waits); err != nil || !waits {
				t.Fatalf("the extra try did not wait an hour: %v", err)
			}
			start := time.Unix(int64(handoverKeyStart), 0)
			f.card("shown", liveClaim(3600))
			f.card("card", map[string]any{"kind": "conversation", "v3_notes_written": true, "started_at": start, "finished_at": start.Add(time.Hour)})
			f.dueNow()
			f.retryDue()
			f.want(session.Pending, session.Modulate)
		})
	}
}

func TestSecondErrorRollingBudget(t *testing.T) {
	f := twoErrors(t)
	f.exec("INSERT INTO session_second_error_budget SELECT now()-interval '23 hours',7200 FROM generate_series(1,5)")
	read := f.gpu.store.ReadDeletion
	f.gpu.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) {
		t.Fatal("read deletion markers with a full budget")
		return false, nil
	}
	for range 2 {
		f.dueNow()
		f.retryDue()
		f.want(session.Failed, session.Soniox)
	}
	f.gpu.store.ReadDeletion = read
	f.exec("UPDATE session_second_error_budget SET opened_at=now()-interval '25 hours'")
	f.dueNow()
	f.retryDue()
	f.retryDue()
	f.want(session.Pending, session.Modulate)
	var seconds float64
	if err := f.pool.QueryRow(t.Context(), "SELECT sum(seconds) FROM session_second_error_budget").Scan(&seconds); err != nil || seconds != 10 {
		t.Fatalf("debit %v %v", seconds, err)
	}
}

func TestSecondErrorOffAndLegacy(t *testing.T) {
	for value, want := range map[string]bool{"": false, "off": false, "count": true, "1": true} {
		setting, err := readChunkRecovery(func(string) (string, bool) { return value, true })
		if err != nil || setting.on() != want {
			t.Fatalf("setting %q: %v", value, err)
		}
	}
	f := newHandoverFixture(t)
	f.admitVendor(session.Soniox)
	f.fail(session.Soniox, vendorFault{context.DeadlineExceeded})
	f.loseVendor(session.Modulate)
	f.expire()
	f.scheduled(false)
	f.gpu.store.SecondError = true
	f.dueNow()
	f.retryDue()
	f.want(session.Failed, session.Modulate)
}

func TestSecondErrorWordsLeaveFinishedNotesAlone(t *testing.T) {
	q := finishedNotes(t, map[string]any{"structured": map[string]any{"title": "Original", "overview": "Text."}, "summary_output_present": true})
	if _, err := q.pool.Exec(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"second_error","phone_retry":true}' WHERE result_revision=2`); err != nil {
		t.Fatal(err)
	}
	if err := q.publishExternal(q.runtime.writer); err != nil {
		t.Fatal(err)
	}
	if err := q.poll(2 * time.Hour); err != nil || q.wakes.Load() != 1 || q.row()["dormant"] != true || q.words(q.sid) != 2 {
		t.Fatalf("unexpected notes wake or missing words: %d %v", q.wakes.Load(), err)
	}
	structured, ok := q.conversation(q.sid)["structured"].(map[string]any)
	if !ok || structured["title"] != "Original" {
		t.Fatal("rewrote notes")
	}
}

func TestSecondErrorIndependentFinalRead(t *testing.T) {
	f := twoErrors(t)
	f.retryDue()
	// Simulate a successful deletion read returning just as its deadline expires.
	f.gpu.store.ReadDeletion = func(ctx context.Context, _ docstore.Live, _ []docstore.DeletionBinding) (bool, error) {
		<-ctx.Done()
		return false, nil
	}
	v := &countingVendor{words: heardWords()}
	if !f.vendor(session.Modulate, v) || v.sends != 1 {
		t.Fatal("deletion deadline consumed final read")
	}
	f.want(session.Complete, session.Modulate)
}

func TestSecondErrorLostBeforeGrant(t *testing.T) {
	f := twoErrors(t)
	reg := prometheus.NewRegistry()
	f.gpu.store.RegisterFinalTry(reg)
	f.retryDue()
	f.gpu.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) {
		return false, context.DeadlineExceeded
	}
	v := &countingVendor{}
	if !f.vendor(session.Modulate, v) || v.sends != 0 {
		t.Fatal("expected a refusal before grant")
	}
	f.want(session.Failed, session.Modulate)
	var seconds float64
	if err := f.pool.QueryRow(t.Context(), "SELECT sum(seconds) FROM session_second_error_budget").Scan(&seconds); err != nil || seconds != 10 {
		t.Fatalf("debit %v %v", seconds, err)
	}
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() == "omi_go_batch_extra_try_total" && family.Metric[0].GetCounter().GetValue() != 0 {
			t.Fatal("counted a grant")
		}
		if family.GetName() == "omi_go_batch_extra_try_outcomes_total" {
			for _, m := range family.Metric {
				if m.Label[0].GetValue() == "before_grant" && m.GetCounter().GetValue() == 1 {
					return
				}
			}
		}
	}
	t.Fatal("missing before_grant outcome")
}

func TestSecondErrorRefusedAfterReply(t *testing.T) {
	for _, reason := range []string{"seal", "storage", "hold", "deleted"} {
		t.Run(reason, func(t *testing.T) {
			f := twoErrors(t)
			f.retryDue()
			ctx := t.Context()
			leases, err := f.gpu.claimVendor(ctx, session.Modulate)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim %v %v", leases, err)
			}
			held := leases[0]
			f.tenant(func(a queue.Admitting) error {
				if ok, grantErr := f.gpu.authorizeVendor(ctx, ctx, ctx, a, held); grantErr != nil || !ok {
					t.Fatalf("grant %v %v", ok, grantErr)
				}
				switch reason {
				case "seal":
					f.exec("INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1)")
				case "deleted":
					f.card("shown", map[string]any{"deleted": true})
				case "storage":
					_, err = f.db.Raw.Doc("users/owner").Set(ctx, map[string]any{"private_cloud_sync_enabled": false})
				case "hold":
					_, err = f.db.Raw.Doc("legal_holds/owner").Set(ctx, map[string]any{"schema_version": "legal_hold.v1", "issuer": "admin", "active": true})
				}
				if err != nil {
					return err
				}
				reads := 0
				f.gpu.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) {
					reads++
					if reads > 1 {
						t.Fatal("retried a lasting refusal")
					}
					return false, nil
				}
				released := false
				ok, err := f.gpu.replyAllowed(ctx, a, held, speech.Transcript{Utterances: heardWords(), Release: func() { released = true }})
				if ok || !released || reads != 1 {
					t.Fatalf("allowed %v released %v reads %d error %v", ok, released, reads, err)
				}
				return err
			})
			f.want(session.Failed, session.Modulate)
			var dropped bool
			if err := f.pool.QueryRow(ctx, "SELECT paid AND result IS NULL FROM session_chunks").Scan(&dropped); err != nil || !dropped {
				t.Fatalf("reply not dropped: %v", err)
			}
		})
	}
}

func TestSecondErrorBilling(t *testing.T) {
	for _, enabled := range []bool{false, true} {
		f := twoErrors(t)
		f.gpu.store.WaiveServiceRecovery = enabled
		f.retryDue()
		f.want(session.Pending, session.Modulate)
		if !f.vendor(session.Modulate, &countingVendor{words: heardWords()}) {
			t.Fatal("missing final vendor try")
		}
		f.want(session.Complete, session.Modulate)
		f.wantPaidCalls(1)
		var gross, billed float64
		if err := f.pool.QueryRow(t.Context(), `SELECT speech_seconds, (SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE request_key LIKE 'speech:%') FROM owner_usage`).Scan(&gross, &billed); err != nil {
			t.Fatal(err)
		}
		if gross <= 0 || (enabled && billed != 0) || (!enabled && billed != gross) {
			t.Fatalf("enabled %v, gross %v, billed %v", enabled, gross, billed)
		}
	}
}
