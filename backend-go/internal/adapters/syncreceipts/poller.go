package syncreceipts

import (
	"cmp"
	"context"
	"slices"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// PollEvery is how often the shared poller asks Postgres whether any waited Go Batch
// session upload has finished: one query per tick per instance, whatever the number of
// waiters.
const PollEvery = 2 * time.Second

// Session names one waited Go Batch session upload.
type Session struct{ Owner, Handle string }

// Poller wakes long polls on Go Batch session handles. Workerd settles them in Postgres
// and leaves no Redis note or wake, so one loop per instance batches every waited handle
// into a single Finished read per tick. It reads nothing while no wait names a session
// handle.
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

func (p *Poller) pending() []Session {
	p.mu.Lock()
	defer p.mu.Unlock()
	var all []Session
	for w := range p.waiters {
		for _, id := range w.ids {
			all = append(all, Session{w.owner, id})
		}
	}
	slices.SortFunc(all, func(a, b Session) int {
		return cmp.Or(cmp.Compare(a.Owner, b.Owner), cmp.Compare(a.Handle, b.Handle))
	})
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

// Run polls until ctx ends: at once when a wait arrives at an idle poller, then every
// PollEvery while any wait names a session handle. A failed read is retried next tick.
func (p *Poller) Run(ctx context.Context) {
	for {
		waited := p.pending()
		if len(waited) == 0 {
			select {
			case <-p.wake:
				continue
			case <-ctx.Done():
				return
			}
		}
		if done, err := p.finished(ctx, waited); err == nil {
			p.deliver(done)
		}
		select {
		case <-p.clock.After(PollEvery):
		case <-ctx.Done():
			return
		}
	}
}
