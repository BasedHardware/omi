package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"sync"
	"time"
)

// drainRegistry owns closed private-cloud sockets at process scope, as Python's
// retain_closed_record_drain and abandon_evicted_record_drain do
// (backend/utils/pusher_record_finish.py):
//
//   - A closed socket's drain (exact-token clears, then seals) is retained, up to
//     maxRetainedDrains. Past the cap it is not retained: its tokens are abandoned instead,
//     which is safe because the socket's receive loop, and so every call it made, has
//     returned before the hand-off.
//   - Abandon stamps abandoned_at only for a socket whose calls have all returned (row 9).
//     At most maxAbandoning sockets abandon at once and maxQueuedAbandons wait, each for at
//     most abandonQueueDeadline; beyond that the tokens stay held for repair's proof.
//   - A socket that ends still holding tokens (an unknown outcome, a failed begin, a held
//     tail) is kept, up to maxHeldSessions, so shutdown can attest its stop. Until then
//     repair releases those tokens only on proof, as for Python.
//   - At shutdown, retained drains get the grace to finish, are then cancelled, and each
//     one whose goroutine has returned is abandoned, with every held socket. A drain still
//     inside a call at the deadline keeps its tokens held: never abandoned_at with I/O
//     outstanding.
type drainRegistry struct {
	m   *metrics
	log *slog.Logger

	mu     sync.Mutex
	closed bool
	// final is set when shutdown starts waiting; later hand-offs leave tokens held.
	final    bool
	retained map[*custodySession]chan struct{}
	held     map[*custodySession]struct{}
	queued   int

	drains       context.Context
	cancelDrains context.CancelFunc
	abandons     context.Context
	stopAbandons context.CancelFunc
	slots        chan struct{}
	work         sync.WaitGroup
}

// Python's bounds: PUSHER_MAX_CLOSED_RECORD_DRAINS as set in production (64), the abandon
// cap (4), MAX_QUEUED_ABANDON_RECORD_DRAINS and ABANDON_QUEUE_DEADLINE_SECONDS.
const (
	maxRetainedDrains    = 64
	maxHeldSessions      = 1024
	maxAbandoning        = 4
	maxQueuedAbandons    = 256
	abandonQueueDeadline = 60 * time.Second
)

func newDrainRegistry(m *metrics, log *slog.Logger) *drainRegistry {
	r := &drainRegistry{m: m, log: log, retained: map[*custodySession]chan struct{}{}, held: map[*custodySession]struct{}{}, slots: make(chan struct{}, maxAbandoning)}
	r.drains, r.cancelDrains = context.WithCancel(context.Background())
	r.abandons, r.stopAbandons = context.WithCancel(context.Background())
	return r
}

// handoff takes a closed socket's custody after its tail. Every call the socket made has
// returned. A fenced socket is left alone: the deletion executor owns its rows.
func (r *drainRegistry) handoff(c *custodySession) {
	if c.fenced {
		r.m.custodyDrains.WithLabelValues("fenced").Inc()
		return
	}
	if len(c.closeRequests) == 0 {
		r.keepHeld(c)
		return
	}
	r.mu.Lock()
	if r.closed || len(r.retained) >= maxRetainedDrains {
		r.mu.Unlock()
		r.m.custodyDrains.WithLabelValues("capacity").Inc()
		r.abandon(c)
		return
	}
	done := make(chan struct{})
	r.retained[c] = done
	r.m.custodyDrainsRetained.Set(float64(len(r.retained)))
	r.work.Add(1)
	r.mu.Unlock()
	r.m.custodyDrains.WithLabelValues("retained").Inc()
	go func() {
		defer r.work.Done()
		defer close(done)
		c.drain(r.drains)
		r.mu.Lock()
		delete(r.retained, c)
		r.m.custodyDrainsRetained.Set(float64(len(r.retained)))
		r.mu.Unlock()
		if len(c.closeRequests) > 0 {
			r.m.custodyDrains.WithLabelValues("cancelled").Inc()
			return
		}
		r.m.custodyDrains.WithLabelValues("completed").Inc()
		r.keepHeld(c)
	}()
}

// keepHeld remembers a settled socket that still holds tokens, for shutdown to abandon.
func (r *drainRegistry) keepHeld(c *custodySession) {
	if len(c.outstanding()) == 0 {
		return
	}
	r.m.custodyDrains.WithLabelValues("held").Inc()
	r.mu.Lock()
	closed := r.closed
	if !closed && len(r.held) < maxHeldSessions {
		r.held[c] = struct{}{}
	}
	r.mu.Unlock()
	if closed {
		// Shutdown has taken its snapshot: abandon now, while the socket is settled.
		r.abandon(c)
	}
}

// abandon queues a settled socket's abandon. Overflow and queue expiry leave the tokens
// held: repair releases them on proof.
func (r *drainRegistry) abandon(c *custodySession) {
	if len(c.outstanding()) == 0 {
		return
	}
	r.mu.Lock()
	if r.final || r.queued >= maxQueuedAbandons {
		r.mu.Unlock()
		r.m.custodyAbandons.WithLabelValues("overflow").Inc()
		return
	}
	r.queued++
	r.work.Add(1)
	r.mu.Unlock()
	go func() {
		defer r.work.Done()
		defer func() {
			r.mu.Lock()
			r.queued--
			r.mu.Unlock()
		}()
		wait := time.NewTimer(abandonQueueDeadline)
		defer wait.Stop()
		select {
		case r.slots <- struct{}{}:
		case <-wait.C:
			r.m.custodyAbandons.WithLabelValues("queue_expired").Inc()
			return
		case <-r.abandons.Done():
			r.m.custodyAbandons.WithLabelValues("cancelled").Inc()
			return
		}
		defer func() { <-r.slots }()
		if c.abandon(r.abandons) {
			r.m.custodyAbandons.WithLabelValues("abandoned").Inc()
			return
		}
		r.m.custodyAbandons.WithLabelValues("cancelled").Inc()
	}()
}

// shutdown gives retained drains grace to finish, cancels the rest, abandons each one whose
// goroutine has returned, and waits for the abandons until ctx ends. It reports drains still
// inside a call: their tokens stay held.
func (r *drainRegistry) shutdown(ctx context.Context, grace time.Duration) error {
	r.mu.Lock()
	r.closed = true
	pending := make(map[*custodySession]chan struct{}, len(r.retained))
	for c, done := range r.retained {
		pending[c] = done
	}
	held := r.held
	r.held = map[*custodySession]struct{}{}
	r.mu.Unlock()
	for c := range held {
		r.abandon(c)
	}
	graceCtx, cancel := context.WithTimeout(ctx, grace)
	for _, done := range pending {
		select {
		case <-done:
		case <-graceCtx.Done():
		}
	}
	cancel()
	r.cancelDrains()
	unsettled := 0
	for c, done := range pending {
		select {
		case <-done:
			if len(c.closeRequests) > 0 {
				// Cancelled mid-drain; a completed drain already went to keepHeld.
				r.abandon(c)
			}
		case <-ctx.Done():
			unsettled++
		}
	}
	r.mu.Lock()
	r.final = true
	r.mu.Unlock()
	finished := make(chan struct{})
	go func() { r.work.Wait(); close(finished) }()
	var errs []error
	select {
	case <-finished:
	case <-ctx.Done():
		r.stopAbandons()
		errs = append(errs, errors.New("pushd custody abandons still running at the shutdown deadline"))
	}
	if unsettled > 0 {
		r.m.custodyDrains.WithLabelValues("unsettled").Add(float64(unsettled))
		errs = append(errs, fmt.Errorf("pushd custody: %d drains still inside a call at the shutdown deadline; their tokens stay held", unsettled))
	}
	return errors.Join(errs...)
}
