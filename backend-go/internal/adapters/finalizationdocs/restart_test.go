package finalizationdocs

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type replayEffects struct{ t *testing.T }

func (p replayEffects) Apply(context.Context, queue.Guarded, finalization.Claim, finalization.Fanout, rules.Effects) error {
	p.t.Error("replayed committed effects")
	return finalization.ErrInvalid
}

func (p replayEffects) Deliver(_ context.Context, _ queue.Guarded, event finalization.IntegrationEvent, targets []finalization.Target, _ finalization.DeliveryBudget) (bool, error) {
	// Restart must settle pending usage, but cannot submit a new delivery.
	if event.FanoutKey != "" || targets != nil {
		p.t.Error("replayed committed delivery")
	}
	return false, nil
}

func TestCompletionRestartBeforeSQLAck(t *testing.T) {
	t.Parallel()
	for _, cut := range []string{"after-fanout", "after-terminal"} {
		t.Run(cut, func(t *testing.T) {
			t.Parallel()
			ctx := t.Context()
			store, bench, req := setup(t)
			h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(Causes()...))
			producer := finalization.Service{Queue: h.Store, Outbox: store}
			intent, err := producer.Admit(ctx, req)
			if err != nil {
				t.Fatal(err)
			}
			leases, err := h.Store.LeaseExternal(ctx, []string{finalization.Kind}, 1)
			if err != nil || len(leases) != 1 {
				t.Fatalf("lease: %v %v", leases, err)
			}
			claim := finalization.Claim{Intent: intent, Epoch: leases[0].Token}
			g := queuetest.Guarded(t, req.Ref.Owner, intent.JobID)
			beginClaim(t, store, g, claim)
			completedRow(t, bench)
			fanout, err := store.ClaimFanout(ctx, g, claim)
			if err != nil || fanout.State != finalization.FanoutAcquired || fanout.Key == "" {
				t.Fatalf("claim: %+v %v", fanout, err)
			}
			if _, err := store.CompleteFanout(ctx, g, claim, true, false); err != nil {
				t.Fatal(err)
			}
			committedAt := store.Clock.Now()
			closedAt := committedAt.Add(time.Minute)
			if cut == "after-terminal" {
				closedAt = committedAt
				if state, err := store.ReconcileCompletion(ctx, g, claim); err != nil || state != finalization.TerminalDeliveryDropped {
					t.Fatalf("close: %v %v", state, err)
				}
			}
			// Lose the response and redeliver under a new SQL lease.
			if err := h.Store.SettleExternal(ctx, intent.JobID, claim.Epoch, queue.Retry(finalization.CauseStore, 0)); err != nil {
				t.Fatal(err)
			}
			store.Clock = clock.Fixed{T: committedAt.Add(time.Minute)}
			probe := replayEffects{t}
			worker := &finalization.Service{Queue: h.Store, Lifecycle: store, Effects: probe, Integrations: probe}
			h.Start(map[string]queue.Handler{finalization.Kind: worker})
			job := h.Settled(intent.JobID)
			if job.Attempts != 2 || job.Token <= claim.Epoch ||
				*job.Outcome != queue.TerminalSuccess || job.Reason == nil || *job.Reason != finalization.CauseDeliveryDropped {
				t.Fatalf("lost committed delivery outcome: %+v", job)
			}
			receipt := read(t, bench, jobs+"/"+intent.JobID)
			if receipt["fanout_key"] != fanout.Key || receipt["fanout_status"] != completed || receipt["terminal_outcome"] != "success" ||
				!field[time.Time](receipt, "fanout_completed_at").Equal(committedAt) || receipt["go_delivery_dropped"] != true ||
				!field[time.Time](receipt, "completed_at").Equal(closedAt) {
				t.Fatalf("replay changed fanout receipt: %v", receipt)
			}
		})
	}
}

func TestQuietRestartAfterReadyBeforeAdmission(t *testing.T) {
	t.Parallel()
	for _, cut := range []string{"undecryptable", "locked-before-replay"} {
		t.Run(cut, func(t *testing.T) {
			t.Parallel()
			ctx := t.Context()
			store, bench, ref := quietFixture(t)
			h := queuetest.Open(t, queuetest.Policy(), finalization.Declaration(Causes()...))
			store.Codec = crypt.New("synthetic-quiet-restart-key-at-least-32-bytes")
			ciphertext, err := store.Codec.SealWithNonce("other-owner", []byte(`[{"text":"synthetic"}]`), make([]byte, 12))
			if err != nil {
				t.Fatal(err)
			}
			if _, openErr := store.Codec.Open(ref.Owner, ciphertext); !errors.Is(openErr, crypt.ErrUnreadable) {
				t.Fatalf("expected owner mismatch: %v", openErr)
			}
			row := read(t, bench, conversationPath)
			row["data_protection_level"], row["transcript_segments"] = "enhanced", ciphertext
			put(t, bench, conversationPath, row)
			a := queuetest.Admitting(t, ref.Owner)
			check, err := store.ArmQuiet(ctx, a, ref, 30, true)
			if err != nil {
				t.Fatal(err)
			}
			setRecordingLease(t, bench, ref, check.Due)
			store.Clock = clock.Fixed{T: check.Due}
			ready, err := store.WakeQuiet(ctx, a, check)
			if err != nil || ready.Action != rules.QuietReady {
				t.Fatalf("ready: %+v %v", ready, err)
			}
			// Stop before Admit. Only the persisted successor can drive the new scanner.
			path := jobs + "/" + finalization.QuietID(ref)
			successor := read(t, bench, path)
			due := field[time.Time](successor, "reconcile_after_at")
			if !due.After(check.Due) || successor["dispatch_generation"] != check.Generation+1 {
				t.Fatalf("missing successor: %v", successor)
			}
			if cut == "locked-before-replay" {
				row = read(t, bench, conversationPath)
				row["is_locked"] = true
				put(t, bench, conversationPath, row)
			}
			store.Clock = clock.Fixed{T: due}
			family := &finalization.Service{Queue: h.Store, Quiet: store, Outbox: store}
			scan := QuietScan{Docs: store.Docs, Family: family, Clock: store.Clock}
			if failed, tickErr := scan.Tick(ctx); tickErr != nil || failed != 0 {
				t.Fatalf("restart: %d failures, %v", failed, tickErr)
			}
			wake, intent, err := family.WakeQuiet(ctx, ready.Check, true)
			if err != nil || wake.Action != rules.QuietStale || intent.JobID != "" {
				t.Fatalf("duplicate wake: %+v %+v %v", wake, intent, err)
			}
			retired := read(t, bench, path)
			row = read(t, bench, conversationPath)
			if retired["status"] != quietDone || retired["reconcile_after_at"] != nil ||
				row["transcript_segments"] != ciphertext || row["data_protection_level"] != "enhanced" {
				t.Fatal("quiet replay lost ciphertext or left a scheduled wake")
			}
			id := finalization.JobID(ref, 1)
			job, err := h.Store.Get(ctx, id)
			if cut == "locked-before-replay" {
				if !errors.Is(err, queue.ErrAbsent) || bench.Exists(t, jobs+"/"+id) ||
					row["finalization_job_id"] != nil || row["status"] != "in_progress" || row["is_locked"] != true {
					t.Fatalf("locked recovery admitted work: %+v %v", job, err)
				}
				return
			}
			if err != nil || job.State != queue.StateBlocked || job.Attempts != 0 ||
				row["finalization_job_id"] != id || read(t, bench, jobs+"/"+id)["status"] != blocked {
				t.Fatalf("lost BYOK binding: %+v %v", job, err)
			}
		})
	}
}
