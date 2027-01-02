package stagedtaskstore

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestResolveCommitsOnlyCandidateAndReplays(t *testing.T) {
	for _, status := range []stagedtasks.TerminalStatus{stagedtasks.Rejected, stagedtasks.Expired} {
		t.Run(string(status), func(t *testing.T) {
			h := openResolutionHarness(t)
			before := h.seedPending()
			receipt, err := h.store.Resolve(t.Context(), h.call, h.request(status))
			if err != nil || !receipt.NewlyResolved || !receipt.ResolvedAt.Equal(h.now) {
				t.Fatalf("first resolution = %+v, %v", receipt, err)
			}
			before["status"], before["resolution_reason"] = string(status), string(status)
			before["expires_at"], before["resolved_at"] = nil, h.now
			h.assertCandidate(before)
			for _, path := range []string{"candidate_resolution_claims/detail", "candidate_integration_outbox/detail", "action_items/detail"} {
				if h.bench.Exists(t, "users/"+h.uid+"/"+path) {
					t.Fatalf("wrote %s", path)
				}
			}
			h.seed("candidate_resolution_claims/detail", map[string]any{"status": "active", "phase": "mutation_started"})
			request := h.request(status)
			request.Reason = "Ignored on replay"
			replay, err := h.store.Resolve(t.Context(), h.call, request)
			receipt.NewlyResolved = false
			if err != nil || replay != receipt {
				t.Fatalf("replay = %+v, %v; want %+v", replay, err, receipt)
			}
			h.assertCandidate(before)
		})
	}
}

func TestControlFallbackAndStrictWrite(t *testing.T) {
	h := openResolutionHarness(t)
	gen, err := h.store.ResolutionGeneration(t.Context(), h.call)
	if err != nil || gen != 0 {
		t.Fatalf("missing control pre-check = %d, %v", gen, err)
	}
	before := h.seedPending()
	h.seed("task_intelligence_control/state", map[string]any{"workflow_mode": "unrecognized", "account_generation": 3})
	gen, err = h.store.ResolutionGeneration(t.Context(), h.call)
	if err != nil || gen != 0 {
		t.Fatalf("malformed control pre-check = %d, %v", gen, err)
	}
	request := h.request(stagedtasks.Rejected)
	request.Generation = 0
	if _, err := h.store.Resolve(t.Context(), h.call, request); !errors.Is(err, errMalformedControl) {
		t.Fatalf("malformed control accepted: %v", err)
	}
	h.assertCandidate(before)
}

func TestResolveChecksFenceAndCancellation(t *testing.T) {
	t.Run("marker after pre-check", func(t *testing.T) {
		h := openResolutionHarness(t)
		before := h.seedPending()
		if gen, err := h.store.ResolutionGeneration(t.Context(), h.call); err != nil || gen != 3 {
			t.Fatalf("pre-check = %d, %v", gen, err)
		}
		h.bench.Mark(t, h.uid, map[string]any{"wipe_status": "wipe_in_progress"})
		if _, err := h.store.Resolve(t.Context(), h.call, h.request(stagedtasks.Rejected)); !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Fatalf("deletion fence = %v", err)
		}
		h.assertCandidate(before)
		h.assertPublishedVersion()
	})

	t.Run("live canceled after staging", func(t *testing.T) {
		h := openResolutionHarness(t)
		before := h.seedPending()
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		live := &cancelBeforeCommit{Call: h.call, ctx: ctx, cancel: cancel}
		if _, err := h.store.Resolve(ctx, live, h.request(stagedtasks.Expired)); !errors.Is(err, context.Canceled) {
			t.Fatalf("canceled resolution = %v", err)
		}
		if live.checks != 3 {
			t.Fatalf("cancellation did not reach the commit check: %d guard checks", live.checks)
		}
		h.assertCandidate(before)
		h.assertPublishedVersion()
	})
}

type cancelBeforeCommit struct {
	apix.Call
	ctx    context.Context
	cancel context.CancelFunc
	checks int
}

func (c *cancelBeforeCommit) Err() error {
	c.checks++
	if c.checks == 3 {
		c.cancel()
	}
	return c.ctx.Err()
}

func TestResolutionRefusesChangingControlAndBlockingClaims(t *testing.T) {
	for _, test := range []struct {
		name, path string
		fields     map[string]any
		want       error
	}{
		{"changed generation", "task_intelligence_control/state", map[string]any{"account_generation": 4}, stagedtasks.ErrResolutionGeneration},
		{"old candidate", "candidates/detail", map[string]any{"account_generation": 2}, stagedtasks.ErrResolutionGeneration},
		{"resolution started", "candidate_resolution_claims/detail", map[string]any{"status": "active", "phase": "mutation_started"}, stagedtasks.ResolutionConflictError("Candidate resolution is already claimed")},
		{"leased claim", "candidate_resolution_claims/detail", map[string]any{"status": "active", "lease_expires_at": time.Unix(1001, 0).UTC()}, stagedtasks.ResolutionConflictError("Candidate resolution is already claimed")},
	} {
		t.Run(test.name, func(t *testing.T) {
			h := openResolutionHarness(t)
			before := h.seedPending()
			fields := test.fields
			if test.path == "candidates/detail" {
				before["account_generation"] = int64(2)
				fields = before
			}
			h.seed(test.path, fields)
			if _, err := h.store.Resolve(t.Context(), h.call, h.request(stagedtasks.Rejected)); !errors.Is(err, test.want) {
				t.Fatalf("resolve = %v, want %v", err, test.want)
			}
			h.assertCandidate(before)
		})
	}
}

func TestConcurrentDecisionsCommitOneTerminalStatus(t *testing.T) {
	h := openResolutionHarness(t)
	before := h.seedPending()
	type decision struct {
		status  stagedtasks.TerminalStatus
		receipt stagedtasks.ResolutionReceipt
		err     error
	}
	start := make(chan struct{})
	results := make(chan decision, 2)
	for _, status := range []stagedtasks.TerminalStatus{stagedtasks.Rejected, stagedtasks.Expired} {
		go func() {
			<-start
			request := h.request(status)
			request.Reason = "User decision"
			receipt, err := h.store.Resolve(t.Context(), h.call, request)
			results <- decision{status: status, receipt: receipt, err: err}
		}()
	}
	close(start)
	winner, loser := <-results, <-results
	if winner.err != nil {
		winner, loser = loser, winner
	}
	if winner.err != nil || !winner.receipt.NewlyResolved {
		t.Fatalf("winner = %+v", winner)
	}
	if !errors.Is(loser.err, stagedtasks.ResolutionConflictError("Candidate already "+string(winner.status))) {
		t.Fatalf("loser = %+v, winner = %+v", loser, winner)
	}
	before["status"], before["resolution_reason"] = string(winner.status), "User decision"
	before["expires_at"], before["resolved_at"] = nil, h.now
	h.assertCandidate(before)
	h.assertPublishedVersion()
}

func TestInvalidCandidatePathRefusesBeforeWrite(t *testing.T) {
	h := openResolutionHarness(t)
	before := h.seedPending()
	request := h.request(stagedtasks.Rejected)
	request.CandidateID = "detail/children/other"
	if _, err := h.store.Resolve(t.Context(), h.call, request); !errors.Is(err, stagedtasks.ErrResolutionMissing) {
		t.Fatalf("slashed Candidate ID = %v", err)
	}
	h.assertCandidate(before)
}

func TestParseWorkflowControl(t *testing.T) {
	control, err := parseWorkflowControl(nil)
	if err != nil || control != (workflowControl{mode: "off", generation: 0}) {
		t.Fatalf("default control = %+v, %v", control, err)
	}
	control, err = parseWorkflowControl(map[string]any{
		"workflow_mode": "shadow", "account_generation": int64(7), "chat_first_ui_enabled": true,
	})
	if err != nil || control != (workflowControl{mode: "shadow", generation: 7}) {
		t.Fatalf("stored control = %+v, %v", control, err)
	}
}

func TestClaimLeaseAndReceiptIdentity(t *testing.T) {
	now := time.Unix(1000, 0).UTC()
	if claimBlocksResolution(map[string]any{"status": "active", "lease_expires_at": now}, now) {
		t.Fatal("a lease expiring now blocked resolution")
	}
	if claimBlocksResolution(map[string]any{"status": "complete", "phase": "mutation_started"}, now) {
		t.Fatal("an inactive claim blocked resolution")
	}
	request := stagedtasks.Resolution{CandidateID: "detail", Generation: 3, Status: stagedtasks.Rejected}
	if id := receiptID(request); id != "receipt_c881b15fad58f575c701cf4c1fc70bae" {
		t.Fatalf("receipt ID = %q", id)
	}
}

type resolutionHarness struct {
	t     *testing.T
	uid   string
	bench docstoretest.Bench
	call  apix.Call
	store *ResolutionStore
	now   time.Time
}

func openResolutionHarness(t *testing.T) *resolutionHarness {
	t.Helper()
	return resolutionBench(t, docstoretest.Open(t))
}

func resolutionBench(t *testing.T, bench docstoretest.Bench) *resolutionHarness {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "candidate-owner-")
	now := time.Unix(1000, 123456000).UTC()
	store, err := NewResolution(bench.Store, redis, clock.Fixed{T: now})
	if err != nil {
		t.Fatal(err)
	}
	return &resolutionHarness{t: t, uid: uid, bench: bench, call: apitest.CallForTest(t, uid), store: store, now: now}
}

func (h *resolutionHarness) request(status stagedtasks.TerminalStatus) stagedtasks.Resolution {
	return stagedtasks.Resolution{CandidateID: "detail", Status: status, Generation: 3}
}

func (h *resolutionHarness) seed(path string, row map[string]any) {
	h.t.Helper()
	if _, err := h.bench.Raw.Doc("users/"+h.uid+"/"+path).Set(h.t.Context(), row); err != nil {
		h.t.Fatal(err)
	}
}

func (h *resolutionHarness) seedPending() map[string]any {
	h.t.Helper()
	h.seed("task_intelligence_control/state", map[string]any{"account_generation": 3, "workflow_mode": "read"})
	fields := map[string]any{
		"candidate_id": "detail", "account_generation": int64(3), "status": "pending", "created_at": h.now,
		"idempotency_key": "seed", "subject_kind": "task", "proposed_action": "create",
		"task_change": map[string]any{"description": "Fixture"}, "source_surface": "manual",
		"capture_confidence": 0.9, "ownership_confidence": 0.9,
		"evidence_refs": []any{map[string]any{"kind": "external", "id": "evidence", "scope": "canonical"}},
		"expires_at":    h.now.Add(-time.Second),
	}
	h.seed("candidates/detail", fields)
	return fields
}

func (h *resolutionHarness) assertCandidate(want map[string]any) {
	h.t.Helper()
	row, err := h.bench.Raw.Doc("users/" + h.uid + "/candidates/detail").Get(h.t.Context())
	if err != nil {
		h.t.Fatal(err)
	}
	gotJSON, err := json.Marshal(row.Data())
	if err != nil {
		h.t.Fatal(err)
	}
	wantJSON, err := json.Marshal(want)
	if err != nil {
		h.t.Fatal(err)
	}
	if string(gotJSON) != string(wantJSON) {
		h.t.Fatalf("candidate = %s; want %s", gotJSON, wantJSON)
	}
}

func (h *resolutionHarness) assertPublishedVersion() {
	h.t.Helper()
	key := promoteVersionKey(h.uid)
	for _, versionKey := range []string{key, compatibilityVersionKey(h.uid)} {
		if got, found, err := h.store.redis.Get(h.t.Context(), versionKey); err != nil || !found || len(got) != 32 {
			h.t.Fatalf("version = %q, %t, %v", got, found, err)
		}
	}
	if reply, err := h.store.redis.Do(h.t.Context(), "EXISTS", key+":writers"); err != nil || reply.Int != 0 {
		h.t.Fatalf("writer ticket remains: %v, %v", reply, err)
	}
}

// TaskWorkflowControl defaults an absent generation to zero but rejects explicit null.
func TestStoredGenerationParity(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		raw   any
		want  int64
		valid bool
	}{
		{"12.0", 12, true}, {12.0, 12, true}, {"12", 12, true}, {12, 12, true}, {int64(12), 12, true},
		{" +1_2.00 ", 12, true}, {"9007199254740993.0", 9007199254740993, true},
		{"12.", 0, false}, {"12.1", 0, false}, {12.1, 0, false}, {"12e0", 0, false}, {"bad", 0, false}, {nil, 0, false}, {"9223372036854775808.0", 0, false},
	} {
		if n, ok := storedInt(tc.raw); ok != tc.valid || n != tc.want {
			t.Errorf("storedInt(%#v) = %d, %t", tc.raw, n, ok)
		}
		control, err := parseWorkflowControl(map[string]any{"account_generation": tc.raw})
		if (err == nil) != tc.valid || control.generation != tc.want {
			t.Errorf("control(%#v) = %+v, %v", tc.raw, control, err)
		}
	}
	if _, err := parseWorkflowControl(map[string]any{"account_generation": "-1.0"}); !errors.Is(err, errMalformedControl) {
		t.Errorf("negative generation: %v", err)
	}
}
