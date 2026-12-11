package main

import (
	"context"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"time"
)

// caseResult is what running one case against the Go draft found.
type caseResult struct {
	ID           string       `json:"id"`
	Rules        []string     `json:"rules"`
	Passed       bool         `json:"passed"`
	Error        string       `json:"error,omitempty"`
	Differences  []difference `json:"differences,omitempty"`
	Comparisons  int          `json:"comparisons"`
	observedCost cost
}

func (r caseResult) costOver() bool {
	for _, d := range r.Differences {
		if d.cost() {
			return true
		}
	}
	return false
}

// bench is what every draft of one run shares: the private emulator project, the provider
// stub and a scratch directory. Drafts (the working tree's, then each mutant's) start on it
// one at a time.
type bench struct {
	host    string
	store   *emulator
	stub    *providerStub
	scratch string
	lanes   []string
}

// session is one running parityd on a bench: the pieces a run needs to execute cases.
type session struct {
	daemon *daemon
	stub   *providerStub
	store  *emulator
	schema *openAPI
	// portCalls is how often the last observed case called each port (kit.Faults.At).
	portCalls map[string]int
}

// openBench starts the provider stub and names the emulator project. cases decide which
// provider lanes the drafts are pointed at.
func openBench(ctx context.Context, cases []*caseFile) (*bench, func() error, error) {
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
	b := &bench{host: host, store: store, stub: stub, scratch: scratch, lanes: sorted}
	return b, func() error { return joinCleanup(stub.close(), os.RemoveAll(scratch)) }, nil
}

// start builds and starts one draft. overlay is empty for the working tree and a
// `go build -overlay` file for a mutant; name keeps each draft's binary apart.
func (b *bench) start(ctx context.Context, t tree, overlay, name string) (*session, func() error, error) {
	dir := filepath.Join(b.scratch, name)
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return nil, nil, err
	}
	binary, err := buildDaemon(ctx, t, dir, overlay)
	if err != nil {
		return nil, nil, err
	}
	d, err := startDaemon(ctx, binary, b.host, b.stub.url, b.lanes)
	if err != nil {
		return nil, nil, err
	}
	return &session{daemon: d, stub: b.stub, store: b.store}, d.stop, nil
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
	compared, err := one.compare(got, goWindow)
	if err != nil {
		result.Error = err.Error()
		return result
	}
	if s.schema != nil {
		s.schema.check(compared, one.When, got)
	}
	result.Differences, result.Comparisons = compared.differences, compared.leaves
	result.Passed = len(compared.differences) == 0
	result.observedCost = got.Cost
	return result
}

// observe drives the Go draft through one case and returns what it did.
func (s *session) observe(ctx context.Context, one *caseFile) (*outcome, window, error) {
	return s.observeWith(ctx, one, func(int, error) bool { return false })
}

// observeWith is observe with a redelivery rule: when redeliver says the first delivery
// failed, the request is sent once more, as a client retrying would.
func (s *session) observeWith(ctx context.Context, one *caseFile, redeliver func(status int, err error) bool) (*outcome, window, error) {
	var none window
	at, err := time.Parse(time.RFC3339, one.Given.Clock)
	if err != nil {
		return nil, none, fmt.Errorf("given.clock: %w", err)
	}
	if elapsed := time.Since(at); elapsed < 24*time.Hour && elapsed > -24*time.Hour {
		return nil, none, fmt.Errorf("given.clock is within a day of the real time")
	}
	if err = s.store.clear(ctx); err != nil {
		return nil, none, err
	}
	if err = s.store.seed(ctx, one.Given.Firestore); err != nil {
		return nil, none, err
	}
	before, err := s.store.dump(ctx)
	if err != nil {
		return nil, none, err
	}
	s.stub.arm(one.Given.Providers)
	reset := map[string]any{
		"unit":  one.Unit,
		"clock": one.Given.Clock, "id_seed": one.Given.IDSeed, "project": s.store.project,
		"redis": one.Given.Redis, "redis_sets": one.Given.RedisSets, "redis_down": one.Given.RedisDown, "faults": one.Given.Faults,
	}
	if err = s.daemon.control(ctx, "POST", "/parity/v1/reset", reset, nil); err != nil {
		return nil, none, err
	}
	started := time.Now()
	status, headers, body, err := s.daemon.send(ctx, one.When)
	if redeliver(status, err) {
		status, headers, body, err = s.daemon.send(ctx, one.When)
	}
	if err != nil {
		return nil, none, fmt.Errorf("request failed: %w", err)
	}
	var quiet struct {
		Quiet bool `json:"quiet"`
	}
	if err = s.daemon.control(ctx, "GET", "/parity/v1/quiesce", nil, &quiet); err != nil {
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
		GateReads  int64          `json:"firestore_gate_reads"`
		FenceReads int64          `json:"firestore_fence_reads"`
		Reads      int64          `json:"firestore_reads"`
		Writes     int64          `json:"firestore_writes"`
		Deletes    int64          `json:"firestore_deletes"`
		PortCalls  map[string]int `json:"port_calls"`
		RedisAfter map[string]any `json:"redis_after"`
	}
	meterPath := "/parity/v1/meter"
	if len(one.Given.RedisObserve) > 0 {
		meterPath += "?" + url.Values{"redis_key": one.Given.RedisObserve}.Encode()
	}
	if err = s.daemon.control(ctx, "GET", meterPath, nil, &meter); err != nil {
		return nil, none, err
	}
	s.portCalls = meter.PortCalls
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
	changed := changedDocuments(before, after)
	if len(changed) > 0 && meter.Writes == 0 && meter.Deletes == 0 {
		return nil, none, fmt.Errorf("changed Firestore documents without a metered write or delete")
	}
	return &outcome{
		Status: status, Headers: headers, Body: body, FirestoreAfter: changed, RedisAfter: meter.RedisAfter, Effects: calls,
		Cost: cost{Reads: meter.Reads, GateReads: meter.GateReads, FenceReads: meter.FenceReads, Writes: meter.Writes, Deletes: meter.Deletes, LLMCalls: llm, LLMPromptBytes: prompt},
	}, window{from: started, to: finished}, nil
}
