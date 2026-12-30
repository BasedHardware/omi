package stagedtaskstore

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type onCommit func()

func (after onCommit) Begin(context.Context, string) func(context.Context, bool) {
	return func(_ context.Context, committed bool) {
		if committed && after != nil {
			after()
		}
	}
}

func TestDisconnectAfterCommit(t *testing.T) {
	for _, route := range []string{"accept", "promote"} {
		t.Run(route, func(t *testing.T) {
			h := openResolutionHarness(t)
			h.seedPromotable()
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: h.call.Principal()})
			var sends reminderCount
			p := Promoter{ResolutionStore: h.store, Items: onCommit(cancel), Sender: &sends}
			var err error
			if route == "accept" {
				_, err = p.AcceptCandidate(ctx, call, 3, "detail", nil)
			} else {
				_, err = p.Promote(ctx, call)
			}
			if err != nil || call.Err() == nil || sends.Load() != 1 {
				t.Fatalf("err=%v, request=%v, reminders=%d", err, call.Err(), sends.Load())
			}
			h.checkDispatch("completed")
			replay, err := p.AcceptCandidate(t.Context(), h.call, 3, "detail", nil)
			if err != nil || replay["newly_resolved"] != false || sends.Load() != 1 {
				t.Fatalf("retry err=%v, fresh=%v, reminders=%d", err, replay["newly_resolved"], sends.Load())
			}
		})
	}
}

func TestLocalFailureStillSendsReminder(t *testing.T) {
	h := openResolutionHarness(t)
	row := h.seedPending()
	row["expires_at"] = h.now.Add(time.Hour)
	h.seed("candidates/detail", row)
	// An invalid integration ID fails only the post-commit integration lookup.
	user := h.bench.Raw.Doc("users/" + h.uid)
	if _, err := user.Set(t.Context(), document{"default_task_integration": "invalid/path"}); err != nil {
		t.Fatal(err)
	}
	var sends reminderCount
	p := Promoter{ResolutionStore: h.store, Items: onCommit(nil), Sender: &sends}
	_, err := p.AcceptCandidate(t.Context(), h.call, 3, "detail", nil)
	if !errors.Is(err, docstore.ErrPath) || sends.Load() != 1 {
		t.Fatalf("err=%v, reminders=%d", err, sends.Load())
	}
	h.checkDispatch("pending")
	if _, err = user.Set(t.Context(), document{"default_task_integration": ""}); err != nil {
		t.Fatal(err)
	}
	replay, err := p.AcceptCandidate(t.Context(), h.call, 3, "detail", nil)
	if err != nil || replay["newly_resolved"] != false || sends.Load() != 1 {
		t.Fatalf("retry err=%v, fresh=%v, reminders=%d", err, replay["newly_resolved"], sends.Load())
	}
	h.checkDispatch("completed")
}

func (h *resolutionHarness) checkDispatch(want string) {
	h.t.Helper()
	row, err := h.bench.Raw.Doc("users/" + h.uid + "/" + outbox + "/detail").Get(h.t.Context())
	if err != nil {
		h.t.Fatal(err)
	}
	if got := row.Data()["status"]; got != want {
		h.t.Fatalf("dispatch status=%v, want %s", got, want)
	}
}

func (h *resolutionHarness) seedPromotable() {
	row := h.seedPending()
	row["expires_at"] = h.now.Add(time.Hour)
	row["source_surface"] = "legacy_staged"
	h.seed("candidates/detail", row)
}

func decision(ctx context.Context, c apix.Call, p Promoter, route string) (document, error) {
	if route == "promote" {
		return p.Promote(ctx, c)
	}
	return p.AcceptCandidate(ctx, c, 3, "detail", nil)
}

func TestDecisionReplyLost(t *testing.T) {
	for _, route := range []string{"accept", "promote"} {
		for _, mode := range []string{"connected", "disconnected"} {
			t.Run(route+"/"+mode, func(t *testing.T) {
				bench, lost := docstoretest.OpenLossy(t, "result_task_id")
				h := resolutionBench(t, bench)
				h.seedPromotable()
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: h.call.Principal()})
				var sends reminderCount
				p := Promoter{ResolutionStore: h.store, Items: onCommit(nil), Sender: &sends}
				first := h.loseReply(ctx, call, p, route, lost, cancel, mode == "disconnected")
				if first.err != nil || lost() != 1 || sends.Load() != 1 || (route == "accept" && first.row["newly_resolved"] != true) {
					t.Fatalf("first err=%v lost=%d sends=%d fresh=%v", first.err, lost(), sends.Load(), first.row["newly_resolved"])
				}
				h.checkDispatch("completed")
				h.checkRetry(p, route, &sends)
			})
		}
	}
}

func (h *resolutionHarness) checkRetry(p Promoter, route string, sends *reminderCount) {
	h.t.Helper()
	if route == "promote" {
		if _, err := p.Promote(h.t.Context(), h.call); !errors.Is(err, stagedtasks.ErrNoTask) {
			h.t.Fatalf("retry promote: %v", err)
		}
	}
	row, err := p.AcceptCandidate(h.t.Context(), h.call, 3, "detail", nil)
	if err != nil || row["newly_resolved"] != false || sends.Load() != 1 {
		h.t.Fatalf("retry err=%v sends=%d fresh=%v", err, sends.Load(), row["newly_resolved"])
	}
}

type decisionResult struct {
	row document
	err error
}

func (h *resolutionHarness) loseReply(ctx context.Context, call apix.Call, p Promoter, route string, lost func() int, cancel context.CancelFunc, disconnect bool) decisionResult {
	h.t.Helper()
	done := make(chan decisionResult, 1)
	go func() {
		row, err := decision(ctx, call, p, route)
		done <- decisionResult{row, err}
	}()
	if !disconnect {
		return <-done
	}
	// Observe the committed row over an independent connection while
	// the proxy is still withholding the reply from the handler.
	for {
		snap, err := h.bench.Raw.Doc("users/" + h.uid + "/candidates/detail").Get(ctx)
		if err != nil {
			cancel()
			<-done
			h.t.Fatal(err)
		}
		if snap.Data()["status"] == "accepted" && lost() == 1 {
			cancel()
			return <-done
		}
		select {
		case r := <-done:
			h.t.Fatalf("returned before disconnect: %v", r.err)
		case <-time.After(time.Millisecond):
		}
	}
}

func TestInterruptedBeforeReminder(t *testing.T) {
	const exitAtCommit = "stopped after the decision committed"
	if route := os.Getenv("TEST_DECISION_EXIT_ROUTE"); route != "" {
		host := os.Getenv(docstoretest.HostEnv)
		if host == "" {
			t.Fatal("missing Firestore emulator")
		}
		docs, err := docstore.Open(t.Context(), docstore.Config{Project: os.Getenv("TEST_DECISION_PROJECT"), Emulator: host})
		if err != nil {
			t.Fatal(err)
		}
		h := resolutionBench(t, docstoretest.Bench{Store: docs})
		call := apitest.CallForTest(t, os.Getenv("TEST_DECISION_OWNER"))
		var sends reminderCount
		p := Promoter{ResolutionStore: h.store, Items: onCommit(func() {
			if sends.Load() == 0 {
				panic(exitAtCommit)
			}
		}), Sender: &sends}
		_, err = decision(t.Context(), call, p, route)
		t.Fatalf("did not exit at commit: %v", err)
	}
	for _, route := range []string{"accept", "promote"} {
		t.Run(route, func(t *testing.T) {
			h := openResolutionHarness(t)
			h.seedPromotable()
			h.seed("candidate_resolution_claims/detail", document{"status": "consumed", "claim_token": "previous"})
			project := strings.SplitN(h.bench.Raw.Collection("users").Path, "/", 3)[1]
			cmd := exec.CommandContext(t.Context(), os.Args[0], "-test.run=^TestInterruptedBeforeReminder$")
			cmd.Env = append(cmd.Environ(), "TEST_DECISION_EXIT_ROUTE="+route, "TEST_DECISION_PROJECT="+project, "TEST_DECISION_OWNER="+h.uid)
			output, err := cmd.CombinedOutput()
			if err == nil || !strings.Contains(string(output), "panic: "+exitAtCommit) {
				t.Fatalf("commit subprocess: %v %s", err, output)
			}
			var sends reminderCount
			p := Promoter{ResolutionStore: h.store, Items: onCommit(nil), Sender: &sends}
			if route == "promote" {
				if _, err = p.Promote(t.Context(), h.call); !errors.Is(err, stagedtasks.ErrNoTask) {
					t.Fatalf("promotion replay: %v", err)
				}
			}
			if sends.Load() != 0 {
				t.Fatal("unexpected automatic send")
			}
			h.checkRetry(p, "accept", &sends)
			h.checkRetry(p, "accept", &sends)
			claim, err := h.bench.Raw.Doc("users/" + h.uid + "/candidate_resolution_claims/detail").Get(t.Context())
			if err != nil || len(claim.Data()) != 2 || claim.Data()["claim_token"] != "previous" || claim.Data()["status"] != "consumed" {
				t.Fatalf("legacy claim changed: %v", err)
			}
		})
	}
}
