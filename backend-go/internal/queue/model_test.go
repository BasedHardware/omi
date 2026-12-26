package queue

import (
	"context"
	"errors"
	"fmt"
	"math/rand/v2"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

const cohortSize = 6

// Each column drives one owner, independent of which replica wins its claim.
// The native fuzzer shrinks the byte stream and writes a replayable corpus entry.
func FuzzQueueModel(f *testing.F) {
	f.Add([]byte{0, 1, 2, 3, 4, 5, 1, 1, 2, 0, 4, 6, 5, 2, 3, 5, 6, 7})
	f.Add([]byte{4, 0, 5, 1, 2, 3, 0, 0, 4, 2, 2, 1, 0, 0, 0, 1, 2, 2, 0})
	for seed := range uint64(3) {
		rng := rand.New(rand.NewPCG(seed, 17))
		trace := make([]byte, 6*cohortSize)
		for i := range trace {
			trace[i] = byte(rng.IntN(256))
		}
		f.Add(trace)
	}
	f.Fuzz(func(t *testing.T, trace []byte) {
		if len(trace) == 0 || len(trace) > 12*cohortSize {
			return
		}
		t.Logf("seed=%x", trace)
		ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
		defer cancel()
		url := pgtest.New(t)
		older := openStore(t, url, testConfig(), testKinds())
		kinds := testKinds()
		kinds[0].Formats = []int{1, 2}
		s := openStore(t, url, testConfig(), kinds)
		s.cfg.Workers = cohortSize
		model := make([]modelJob, cohortSize)
		for i := range model {
			key := fmt.Sprintf("j%d", i)
			n := demo(key, key)
			n.Format += int(trace[i%len(trace)] >> 7)
			model[i] = modelJob{key: key, format: n.Format, state: StateReady}
			enqueue(t, ctx, s, n)
		}
		modelLostReply(t, ctx, s)
		modelDrain(t, ctx, s, trace[0])
		for i := range model {
			model[i].check(t, ctx, s)
		}
		for offset := 0; offset < len(trace)+cohortSize; offset += cohortSize {
			active := modelClaims(t, ctx, s, older, model)
			for i := range model {
				op := byte(7) // finish all remaining work after the input ends
				if offset+i < len(trace) {
					op = trace[offset+i]
				}
				m := &model[i]
				if r := active[m.key]; r != nil {
					m.drive(t, ctx, r, op)
					delete(active, m.key)
				} else if !m.terminal() {
					t.Fatalf("%s starved at %d", m.key, offset)
				}
				m.check(t, ctx, s)
			}
			if len(active) > 0 {
				t.Fatalf("unexpected jobs: %v", active)
			}
		}
		for i := range model {
			if !model[i].terminal() {
				t.Fatalf("unfinished: %+v", model[i])
			}
		}
		modelFairness(t, ctx, s, trace)
	})
}

type modelJob struct {
	key                          string
	format, attempts, failures   int
	state                        State
	gated, erased, paused, saved bool
	last                         *Run
}

func (m *modelJob) terminal() bool {
	return m.erased || m.state == StateCompleted || m.state == StateParked
}

func modelLostReply(t *testing.T, ctx context.Context, s *Store) {
	t.Helper()
	claimCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	trace := &lostCommitReply{cancel: cancel}
	cfg := s.pool.Config()
	cfg.ConnConfig.Tracer = trace
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	local := &Store{pool: pool, kinds: s.kinds, cfg: s.cfg, clock: s.clock}
	if _, err := tryClaim(claimCtx, local); !errors.Is(err, context.Canceled) || trace.err != nil {
		t.Fatalf("lost reply: %v, commit: %v", err, trace.err)
	}
}

func modelDrain(t *testing.T, ctx context.Context, s *Store, mask byte) {
	t.Helper()
	entered := make(chan *Run, cohortSize)
	w, reports := run(t, ctx, s, funcHandler{work: func(work context.Context, r *Run) Outcome {
		select {
		case entered <- r:
		case <-work.Done():
		}
		<-work.Done()
		return Abort()
	}})
	defer w.Stop()
	seen := map[string]bool{}
	for range cohortSize {
		select {
		case r := <-entered:
			if seen[r.job.Key] || r.job.Attempts != 1 {
				t.Fatalf("duplicate or charged before dispatch: %+v", r.job)
			}
			seen[r.job.Key] = true

		case <-ctx.Done():
			t.Fatal(ctx.Err())
		}
	}
	for i := range cohortSize {
		if mask&(1<<i) != 0 {
			due(t, ctx, s, fmt.Sprintf("j%d", i))
		}
	}
	grace, cancel := context.WithCancel(ctx)
	cancel()
	if err := w.Drain(grace); !errors.Is(err, context.Canceled) {
		t.Fatalf("drain: %v", err)
	}
	w.Stop()
	if errs := reports.all(); len(errs) != 0 {
		t.Fatal(errs)
	}
}

// Advance only timers. A dead worker's token and charge survive until takeover.
func modelClaims(t *testing.T, ctx context.Context, s, older *Store, model []modelJob) map[string]*Run {
	t.Helper()
	if _, err := s.pool.Exec(ctx, `UPDATE queue_tenants SET check_after=now();
UPDATE queue_jobs SET run_at=now(),ready_at=CASE WHEN state='blocked' THEN ready_at ELSE now() END,
lease_until=CASE WHEN state='leased' THEN now() END WHERE outcome IS NULL`); err != nil {
		t.Fatal(err)
	}
	var wg sync.WaitGroup
	out := make(chan *Run, cohortSize*2)
	for _, peer := range []*Store{older, s, older, s} {
		wg.Go(func() {
			for {
				r, err := tryClaim(ctx, peer)
				if errors.Is(err, ErrAbsent) {
					return
				}
				if errors.Is(err, errRescheduled) {
					continue
				}
				if err != nil {
					t.Error(err)
					return
				}
				if peer == older && r.job.Format != 1 {
					t.Errorf("old replica took format %d", r.job.Format)
				}
				select {
				case out <- r:
				case <-ctx.Done():
					return
				}
			}
		})
	}
	wg.Wait()
	close(out)
	active := map[string]*Run{}
	for r := range out {
		if active[r.job.Key] != nil {
			t.Fatalf("duplicate claim: %s", r.job.Key)
		}
		active[r.job.Key] = r
	}
	for _, m := range model {
		if m.terminal() {
			continue
		}
		if m.gated && m.attempts < s.cfg.MaxAttempts {
			if active[m.key] != nil {
				t.Fatalf("ungated run: %s", m.key)
			}
			r, err := resume(ctx, s, m.key)
			if err != nil {
				t.Fatal(err)
			}
			active[m.key] = r
		}
	}
	return active
}

func (m *modelJob) drive(t *testing.T, ctx context.Context, r *Run, op byte) {
	t.Helper()
	if m.terminal() || r.job.Format != m.format || r.job.Attempts != m.attempts+1 {
		t.Fatalf("claim %+v for %+v", r.job, m)
	}
	if m.last != nil {
		m.reject(t, ctx)
	}
	m.last = r
	m.paused = false
	s := r.store
	if op&8 != 0 {
		due(t, ctx, s, m.key)
	}
	if op&16 != 0 {
		if err := s.renew(ctx, r.lease); err != nil {
			t.Fatal(err)
		}
	}
	if op&32 != 0 {
		m.saved = true
		if err := r.Save(ctx, "late", []byte("42")); err != nil {
			t.Fatal(err)
		}
	}
	if op&64 != 0 {
		due(t, ctx, s, m.key)
	}
	if m.attempts == s.cfg.MaxAttempts {
		if r.job.intent == nil || *r.job.intent != CauseLeaseExpired {
			t.Fatalf("work after exhaustion: %+v", r.job)
		}
		m.state = StateParked
		m.attempts++
		if err := r.step(ctx); err != nil {
			t.Fatal(err)
		}
		return
	}
	if r.job.intent != nil || (m.gated && r.Secret() == "") {
		t.Fatalf("unexpected handoff: %+v", r.job)
	}
	if op%8 == 3 {
		if err := s.renew(ctx, r.lease); err != nil {
			t.Fatal(err)
		}
	}
	r.handler = funcHandler{work: func(context.Context, *Run) Outcome { return m.action(op) }}
	if op%8 == 7 {
		replay := make(chan error, 1)
		go func() { replay <- Done().apply(ctx, r) }()
		first, second := r.step(ctx), <-replay
		if first != nil {
			first, second = second, first
		}
		if first != nil || !errors.Is(second, ErrLease) {
			t.Fatalf("finish replies: %v, %v", first, second)
		}
	} else if err := r.step(ctx); err != nil {
		t.Fatal(err)
	}
	if m.erased {
		if err := s.EraseQueue(ctx, m.key); err != nil {
			t.Fatal(err)
		}
	}
}

func (m *modelJob) action(op byte) Outcome {
	m.state = StateWaiting
	if m.gated {
		m.state = StateBlocked
	}
	switch op % 8 {
	case 0:
		m.attempts++
		m.state = StateLeased
		return Abort()
	case 1, 2:
		m.attempts++
		if m.attempts >= 3 || (op%8 == 1 && m.failures == 1) {
			m.state = StateParked
		}
		if op%8 == 1 {
			m.failures++
			return Fail("vendorrejected")
		}
		return Retry("transport", time.Hour)
	case 3:
		m.paused = true
		return Hold("accountdeleting", time.Hour)
	case 4:
		m.gated = true
		m.state = StateBlocked
		return BlockForSecret()
	case 5:
		return Yield("transport", time.Hour)
	case 6:
		m.erased = true
		return Abort()
	default:
		m.attempts++
		m.state = StateCompleted
		return Done()
	}
}

func (m *modelJob) reject(t *testing.T, ctx context.Context) {
	t.Helper()
	if err := m.last.store.renew(ctx, m.last.lease); !errors.Is(err, ErrLease) {
		t.Fatalf("old token renewed %s: %v", m.key, err)
	}
	if err := Done().apply(ctx, m.last); !errors.Is(err, ErrLease) {
		t.Fatalf("old token finished %s: %v", m.key, err)
	}
}

func (m *modelJob) check(t *testing.T, ctx context.Context, s *Store) {
	t.Helper()
	if m.last != nil && (m.erased || m.state != StateLeased) {
		m.reject(t, ctx)
	}
	j, err := s.Get(ctx, m.key)
	if m.erased {
		var remains bool
		e := s.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM queue_tenants WHERE uid=$1)
OR EXISTS(SELECT FROM queue_lanes WHERE uid=$1) OR EXISTS(SELECT FROM queue_jobs WHERE uid=$1)`, m.key).Scan(&remains)
		if !errors.Is(err, ErrAbsent) || e != nil || remains {
			t.Fatalf("erase %s: %v %v remains=%v", m.key, err, e, remains)
		}
		return
	}
	if err != nil || j.State != m.state || j.Attempts != m.attempts || j.DeterministicAttempts != m.failures || j.Gated != m.gated {
		t.Fatalf("want %+v, got %+v %v", m, j, err)
	}
	if m.saved && (j.Step != "late" || string(j.Checkpoint) != "42") {
		t.Fatalf("lost checkpoint: %+v", j)
	}
	if (j.Outcome != nil) != m.terminal() || m.state == StateCompleted && *j.Outcome != TerminalSuccess || m.state == StateParked && *j.Outcome != TerminalFailure {
		t.Fatalf("wrong outcome: %+v", j)
	}
	if m.paused {
		var paused bool
		if err := s.pool.QueryRow(ctx, "SELECT check_after>clock_timestamp() FROM queue_tenants WHERE uid=$1", m.key).Scan(&paused); err != nil || !paused {
			t.Fatalf("hold %s: %v", m.key, err)
		}
	}
}

func modelFairness(t *testing.T, ctx context.Context, s *Store, trace []byte) {
	t.Helper()
	pending := map[string]bool{}
	for i := range cohortSize {
		owner := fmt.Sprintf("owner%d", i)
		for n := range 1 + int(trace[i%len(trace)]%4) {
			job := enqueue(t, ctx, s, demo(fmt.Sprintf("%s-%d", owner, n), owner))
			pending[job.Key] = true
		}
	}
	served := map[string]bool{}
	for len(pending) > 0 {
		r := claim(t, ctx, s)
		if !pending[r.job.Key] {
			t.Fatalf("unexpected claim %s", r.job.Key)
		}
		delete(pending, r.job.Key)
		if len(served) < cohortSize && served[r.job.Tenant] {
			t.Fatalf("served %s twice before all owners", r.job.Tenant)
		}
		served[r.job.Tenant] = true
		apply(t, r, Done())
	}
}
