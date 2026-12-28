package syncreceipts

import (
	"cmp"
	"context"
	"slices"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	// PollEvery separates successful passes and is the initial error pause.
	PollEvery     = 2 * time.Second
	pollTimeout   = 10 * time.Second
	readTimeout   = 5 * time.Second
	maxPause      = 30 * time.Second
	pollBatchSize = 128
)

// Session names one waited Go Batch session upload.
type Session struct{ Owner, Handle string }

// Poller covers older workers, lost hints and other terminal transitions.
// One loop per instance reads bounded batches in sequence while watches exist.
type Poller struct {
	finished func(context.Context, []Session) ([]Session, error)
	clock    clock.Clock

	mu      sync.Mutex
	waiters map[*watch]struct{}
	wake    chan struct{}
}

type watch struct {
	owner string
	ids   []string
	ready chan []string
}

// NewPoller returns a poller; Run must be running for a watch to fire. finished returns the
// named uploads that are terminal (sessionstore.Store.Finished).
func NewPoller(finished func(context.Context, []Session) ([]Session, error), c clock.Clock) *Poller {
	return &Poller{finished: finished, clock: c, waiters: map[*watch]struct{}{}, wake: make(chan struct{}, 1)}
}

// watch registers the owner's session handles. The channel receives the finished ones
// once; stop unregisters.
func (p *Poller) watch(owner string, ids []string) (<-chan []string, func()) {
	w := &watch{owner: owner, ids: ids, ready: make(chan []string, 1)}
	p.mu.Lock()
	p.waiters[w] = struct{}{}
	p.mu.Unlock()
	select {
	case p.wake <- struct{}{}:
	default:
	}
	return w.ready, func() {
		p.mu.Lock()
		delete(p.waiters, w)
		p.mu.Unlock()
	}
}

func compareSession(a, b Session) int {
	return cmp.Or(cmp.Compare(a.Owner, b.Owner), cmp.Compare(a.Handle, b.Handle))
}

func (p *Poller) pending() []Session {
	p.mu.Lock()
	defer p.mu.Unlock()
	var all []Session
	for w := range p.waiters {
		for _, id := range w.ids {
			all = append(all, Session{w.owner, id})
		}
	}
	slices.SortFunc(all, compareSession)
	return slices.Compact(all)
}

func (p *Poller) deliver(finished []Session) {
	done := make(map[Session]bool, len(finished))
	for _, s := range finished {
		done[s] = true
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	for w := range p.waiters {
		var ready []string
		for _, id := range w.ids {
			if done[Session{w.owner, id}] {
				ready = append(ready, id)
			}
		}
		if len(ready) > 0 {
			select {
			case w.ready <- ready:
			default:
			}
			delete(p.waiters, w)
		}
	}
}

// One deadline covers the whole pass. Resume after a failed batch so a slow
// prefix cannot starve later waits. Watches can come and go between passes,
// so the cursor is a session key, not an offset into the previous snapshot.
func (p *Poller) poll(ctx context.Context, waited []Session, next Session) (Session, bool) {
	read, cancel := context.WithTimeout(ctx, pollTimeout)
	defer cancel()
	start, _ := slices.BinarySearchFunc(waited, next, compareSession)
	if start > 0 && start < len(waited) {
		waited = slices.Concat(waited[start:], waited[:start])
	}
	var ready []Session
	var err error
	for len(waited) > 0 && read.Err() == nil {
		n := min(len(waited), pollBatchSize)
		batch, stop := context.WithTimeout(read, readTimeout)
		var done []Session
		done, err = p.finished(batch, waited[:n:n])
		if err == nil {
			err = batch.Err()
		}
		stop()
		waited = waited[n:]
		if err != nil {
			break
		}
		ready = append(ready, done...)
	}
	if len(ready) > 0 && ctx.Err() == nil {
		p.deliver(ready)
	}
	if len(waited) > 0 {
		return waited[0], false
	}
	return Session{}, err == nil
}

// Run polls until ctx ends. Only an idle poller wakes immediately.
func (p *Poller) Run(ctx context.Context) {
	var next Session
	pause := PollEvery
	for ctx.Err() == nil {
		waited := p.pending()
		if len(waited) == 0 {
			next = Session{}
			select {
			case <-p.wake:
				continue
			case <-ctx.Done():
				return
			}
		}
		var ok bool
		next, ok = p.poll(ctx, waited, next)
		if ok {
			pause = PollEvery
		}
		select {
		case <-p.clock.After(pause):
			if !ok {
				pause = min(2*pause, maxPause)
			}
		case <-ctx.Done():
			return
		}
	}
}
