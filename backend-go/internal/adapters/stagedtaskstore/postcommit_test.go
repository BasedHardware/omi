package stagedtaskstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
			row := h.seedPending()
			row["expires_at"] = h.now.Add(time.Hour)
			row["source_surface"] = "legacy_staged"
			h.seed("candidates/detail", row)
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
