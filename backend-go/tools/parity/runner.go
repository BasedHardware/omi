package main

import (
	"context"
	"fmt"
	"os"
	"sort"
	"time"
)

// caseResult is what running one case against the Go draft found.
type caseResult struct {
	ID          string       `json:"id"`
	Rules       []string     `json:"rules"`
	Passed      bool         `json:"passed"`
	Error       string       `json:"error,omitempty"`
	Differences []difference `json:"differences,omitempty"`
	Comparisons int          `json:"comparisons"`
}

func (r caseResult) costOver() bool {
	for _, d := range r.Differences {
		if d.cost() {
			return true
		}
	}
	return false
}

// session is one parityd, one provider stub and one private emulator project: the pieces a
// run needs to execute cases.
type session struct {
	daemon *daemon
	stub   *providerStub
	store  *emulator
	schema *openAPI
}

// openSession builds and starts the Go draft. overlay is empty except for a mutant.
func openSession(ctx context.Context, t tree, overlay string, cases []*caseFile) (*session, func() error, error) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" {
		return nil, nil, fmt.Errorf("FIRESTORE_EMULATOR_HOST is not set: run `make parity UNIT=<id>`, which starts the emulator")
	}
	store, err := newEmulator(host, fmt.Sprintf("demo-parity-go-%d", os.Getpid()))
	if err != nil {
		return nil, nil, err
	}
	scratch, err := os.MkdirTemp("", "parity-run-")
	if err != nil {
		return nil, nil, err
	}
	binary, err := buildDaemon(ctx, t, scratch, overlay)
	if err != nil {
		return nil, nil, joinCleanup(err, os.RemoveAll(scratch))
	}
	stub, err := startStub(ctx)
	if err != nil {
		return nil, nil, joinCleanup(err, os.RemoveAll(scratch))
	}
	lanes := map[string]bool{}
	for _, one := range cases {
		for _, row := range one.Given.Providers {
			lanes[row.Lane] = true
		}
	}
	sorted := make([]string, 0, len(lanes))
	for lane := range lanes {
		sorted = append(sorted, lane)
	}
	sort.Strings(sorted)
	d, err := startDaemon(ctx, binary, host, stub.url, sorted)
	if err != nil {
		return nil, nil, joinCleanup(err, stub.close(), os.RemoveAll(scratch))
	}
	closeAll := func() error { return joinCleanup(d.stop(), stub.close(), os.RemoveAll(scratch)) }
	return &session{daemon: d, stub: stub, store: store}, closeAll, nil
}

func joinCleanup(first error, rest ...error) error {
	for _, err := range rest {
		if first == nil {
			first = err
		}
	}
	return first
}

// run executes one case: clear the project, seed `given`, reset the daemon, send `when`,
// wait for background work, read back what changed, then compare with Python's `then`.
func (s *session) run(ctx context.Context, one *caseFile) caseResult {
	result := caseResult{ID: one.ID, Rules: one.Rules}
	got, goWindow, err := s.observe(ctx, one)
	if err != nil {
		result.Error = err.Error()
		return result
	}
	want := one.Then
	if one.ExpectGo != nil {
		want = one.ExpectGo
	}
	want, normalized, err := normalize(one.Normalize, want, got, goWindow)
	if err != nil {
		result.Error = err.Error()
		return result
	}
	compared := compareOutcome(want, normalized)
	if s.schema != nil {
		s.schema.check(compared, one.When, got)
	}
	result.Differences, result.Comparisons = compared.differences, compared.leaves
	result.Passed = len(compared.differences) == 0
	return result
}

// observe drives the Go draft through one case and returns what it did.
func (s *session) observe(ctx context.Context, one *caseFile) (*outcome, window, error) {
	var none window
	at, err := time.Parse(time.RFC3339, one.Given.Clock)
	if err != nil {
		return nil, none, fmt.Errorf("given.clock: %w", err)
	}
	if elapsed := time.Since(at); elapsed < 24*time.Hour && elapsed > -24*time.Hour {
		return nil, none, fmt.Errorf("given.clock is within a day of the real time")
	}
	if err := s.store.clear(ctx); err != nil {
		return nil, none, err
	}
	if err := s.store.seed(ctx, one.Given.Firestore); err != nil {
		return nil, none, err
	}
	before, err := s.store.dump(ctx)
	if err != nil {
		return nil, none, err
	}
	s.stub.arm(one.Given.Providers)
	reset := map[string]any{
		"clock": one.Given.Clock, "id_seed": one.Given.IDSeed, "project": s.store.project,
		"redis": one.Given.Redis, "faults": one.Given.Faults,
	}
	if err := s.daemon.control(ctx, "POST", "/parity/v1/reset", reset, nil); err != nil {
		return nil, none, err
	}
	started := time.Now()
	status, headers, body, _, err := s.daemon.send(ctx, one.When)
	if err != nil {
		return nil, none, fmt.Errorf("request failed: %w", err)
	}
	var quiet struct {
		Quiet bool `json:"quiet"`
	}
	if err := s.daemon.control(ctx, "GET", "/parity/v1/quiesce", nil, &quiet); err != nil {
		return nil, none, err
	}
	if !quiet.Quiet {
		return nil, none, fmt.Errorf("background work did not finish: the unit left a task running")
	}
	finished := time.Now()
	after, err := s.store.dump(ctx)
	if err != nil {
		return nil, none, err
	}
	var meter struct {
		Reads   int64 `json:"firestore_reads"`
		Writes  int64 `json:"firestore_writes"`
		Deletes int64 `json:"firestore_deletes"`
	}
	if err := s.daemon.control(ctx, "GET", "/parity/v1/meter", nil, &meter); err != nil {
		return nil, none, err
	}
	calls, unmatched, prompt := s.stub.taken()
	if len(unmatched) > 0 {
		return nil, none, fmt.Errorf("provider call matched no given.providers row: %s", unmatched[0])
	}
	llm := map[string]int64{}
	for _, call := range calls {
		if len(call.Lane) > 4 && call.Lane[:4] == "llm." {
			llm[call.Lane]++
		}
	}
	return &outcome{
		Status: status, Headers: headers, Body: body, FirestoreAfter: changedDocuments(before, after), Effects: calls,
		Cost: cost{Reads: meter.Reads, Writes: meter.Writes, Deletes: meter.Deletes, LLMCalls: llm, LLMPromptBytes: prompt},
	}, window{from: started, to: finished}, nil
}
