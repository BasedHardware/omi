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
	activeCloses, outstandingCloses int
	m                               *metrics
	log                             *slog.Logger

	mu     sync.Mutex
	closed bool
	// final is set when shutdown starts waiting; later hand-offs leave tokens held.
	final    bool
	retained map[*custodySession]chan struct{}
	held     map[*custodySession]struct{}
	queued   int

	// stopDrains is closed when shutdown cancels retained drains; stopAbandons when the
	// shutdown deadline ends running abandons.
	stopDrains   chan struct{}
	stopLearning chan struct{}
	watching     int
	stopAbandons chan struct{}
	slots        chan struct{}
	// drainWork counts retained drain goroutines; abandonWork counts abandons. abandonWork
	// is added to only under mu and before final, so shutdown's Wait never races an Add.
	drainWork   sync.WaitGroup
	abandonWork sync.WaitGroup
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
	return &drainRegistry{
		m: m, log: log, retained: map[*custodySession]chan struct{}{}, held: map[*custodySession]struct{}{},
		stopLearning: make(chan struct{}), slots: make(chan struct{}, maxAbandoning), stopDrains: make(chan struct{}), stopAbandons: make(chan struct{}),
	}
}

// handoff takes a closed socket's custody after its tail. Every call the socket made has
// returned. A fenced socket is left alone: the deletion executor owns its rows.
func (r *drainRegistry) handoff(ctx context.Context, c *custodySession) {
	if c.fenced {
		r.m.custodyDrains.WithLabelValues("fenced").Inc()
		return
	}
	if len(c.closeRequests) == 0 && c.pendingWake == "" {
		r.keepHeld(ctx, c)
		return
	}
	r.mu.Lock()
	if r.closed || len(r.retained) >= maxRetainedDrains {
		r.mu.Unlock()
		r.m.custodyDrains.WithLabelValues("capacity").Inc()
		r.abandon(ctx, c)
		return
	}
	done := make(chan struct{})
	r.retained[c] = done
	r.m.custodyDrainsRetained.Set(float64(len(r.retained)))
	r.drainWork.Add(1)
	r.mu.Unlock()
	r.m.custodyDrains.WithLabelValues("retained").Inc()
	go func() {
		defer r.drainWork.Done()
		defer close(done)
		drainCtx, cancel := until(ctx, r.stopDrains)
		c.drain(drainCtx)
		cancel()
		r.mu.Lock()
		delete(r.retained, c)
		r.m.custodyDrainsRetained.Set(float64(len(r.retained)))
		r.mu.Unlock()
		if len(c.closeRequests) > 0 {
			// Cancelled at shutdown. The drain's last call has returned: the socket is
			// settled, so its stop may be attested.
			r.m.custodyDrains.WithLabelValues("cancelled").Inc()
			r.abandon(ctx, c)
			return
		}
		r.m.custodyDrains.WithLabelValues("completed").Inc()
		r.keepHeld(ctx, c)
	}()
}

// keepHeld remembers a settled socket that still holds tokens, for shutdown to abandon.
func (r *drainRegistry) keepHeld(ctx context.Context, c *custodySession) {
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
		r.abandon(ctx, c)
	}
}

// abandon queues a settled socket's abandon. Overflow, queue expiry and a hand-off after
// shutdown's final wait leave the tokens held: repair releases them on proof.
func (r *drainRegistry) abandon(ctx context.Context, c *custodySession) {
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
	r.abandonWork.Add(1)
	r.mu.Unlock()
	go func() {
		defer r.abandonWork.Done()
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
		case <-r.stopAbandons:
			r.m.custodyAbandons.WithLabelValues("cancelled").Inc()
			return
		}
		defer func() { <-r.slots }()
		abandonCtx, cancel := until(ctx, r.stopAbandons)
		defer cancel()
		if c.abandon(abandonCtx) {
			r.m.custodyAbandons.WithLabelValues("abandoned").Inc()
			return
		}
		r.m.custodyAbandons.WithLabelValues("cancelled").Inc()
	}()
}

// shutdown abandons every held socket, gives retained drains grace to finish, then cancels
// them; each cancelled drain abandons its tokens once its last call returns. It waits for
// drains and abandons until ctx ends, and reports drains still inside a call: their tokens
// stay held, never abandoned with I/O outstanding.
func (r *drainRegistry) shutdown(ctx context.Context, grace time.Duration) error {
	r.mu.Lock()
	if r.closed {
		r.mu.Unlock()
		return errors.New("pushd custody drains already shut down")
	}
	r.closed = true
	close(r.stopLearning)
	held := r.held
	r.held = map[*custodySession]struct{}{}
	r.mu.Unlock()
	for c := range held {
		r.abandon(ctx, c)
	}
	graceCtx, cancel := context.WithTimeout(ctx, grace)
	waitGroup(graceCtx, &r.drainWork)
	cancel()
	close(r.stopDrains)
	waitGroup(ctx, &r.drainWork)
	r.mu.Lock()
	r.final = true
	unsettled := len(r.retained)
	r.mu.Unlock()
	var errs []error
	if !waitGroup(ctx, &r.abandonWork) {
		close(r.stopAbandons)
		errs = append(errs, errors.New("pushd custody abandons still running at the shutdown deadline"))
	}
	if unsettled > 0 {
		r.m.custodyDrains.WithLabelValues("unsettled").Add(float64(unsettled))
		errs = append(errs, fmt.Errorf("pushd custody: %d drains still inside a call at the shutdown deadline; their tokens stay held", unsettled))
	}
	return errors.Join(errs...)
}

// until is parent without its cancellation, cancelled instead once stop is closed: drains
// and abandons outlive the socket or shutdown call that started them, and end only when the
// registry stops them.
func until(parent context.Context, stop <-chan struct{}) (context.Context, context.CancelFunc) {
	ctx, cancel := context.WithCancel(context.WithoutCancel(parent))
	go func() {
		select {
		case <-stop:
			cancel()
		case <-ctx.Done():
		}
	}()
	return ctx, cancel
}

// waitGroup waits for wg until ctx ends and reports whether wg finished.
func waitGroup(ctx context.Context, wg *sync.WaitGroup) bool {
	done := make(chan struct{})
	go func() { wg.Wait(); close(done) }()
	select {
	case <-done:
		return true
	case <-ctx.Done():
		return false
	}
}

// A marker can outlive its socket. Keep only the identifiers and ports, release
// the custody slot immediately, and stop waiting when shutdown begins.
func (r *drainRegistry) awaitAudio(ctx context.Context, tokens recordTokens, speaker speakerLearner, uid, cid string, sealedAt float64) {
	const maxWatching = 128 // pusher_playback_coordinator.MAX_CONVERSATIONS
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.closed || r.watching >= maxWatching {
		r.m.speakerLearningTasks.WithLabelValues("retry", "dropped").Inc()
		return
	}
	r.watching++
	r.drainWork.Go(func() {
		defer func() { r.mu.Lock(); r.watching--; r.mu.Unlock() }()
		wait, cancel := until(ctx, r.stopLearning)
		defer cancel()
		ready, err := tokens.WaitForProjection(wait, uid, cid, sealedAt)
		if err != nil && wait.Err() == nil {
			r.log.Warn("pushd projection read failed", "error_type", errorType(err))
		}
		if ready && err == nil && wait.Err() == nil {
			wakeLearning(wait, speaker, uid, cid, r.log)
		}
	})
}

func wakeLearning(ctx context.Context, speaker speakerLearner, uid, cid string, log *slog.Logger) {
	if err := speaker.ProjectionApplied(ctx, uid, cid); err != nil {
		log.Warn("pushd speaker retry failed", "error_type", errorType(err))
	}
}
