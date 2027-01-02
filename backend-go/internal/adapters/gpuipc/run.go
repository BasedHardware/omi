package gpuipc

import (
	"context"
	"errors"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Source binds a candidate to a single attempt, canceled on lease loss.
type Source[L Lease] interface {
	Claim(context.Context, gpufeed.Unit) (context.Context, L, error)
}

// Lease owns all external I/O. Release ends the attempt, including on cancellation.
type Lease interface {
	FetchDecrypt(context.Context) ([]byte, bool, error)
	Authorize(context.Context) error
	Publish(context.Context, Reply) error
	Release()
}

// CheckedLease spends its one-shot grant only when a slot is available.
// Every subsequent model dispatch must obtain a fresh non-consuming check.
type CheckedLease interface {
	Lease
	Dispatch() gpufeed.Dispatch
	RecheckGPU(context.Context) error
}

// Stats measures aggregate slot time across the whole finite replay.
type Stats struct {
	Published, Dropped, Retired int
	Busy, Empty, IPC, Elapsed   time.Duration
}

// A slot is returned exactly once, after every assigned attempt has settled.
type slot struct {
	client              Client
	remaining           int
	retire              bool
	busy, wait, elapsed time.Duration
}

type event struct {
	id   uint64
	req  *request
	send chan *slot
	lost <-chan struct{}
	at   time.Time
	slot *slot
	err  error
}

func prepare(ctx context.Context, lease Lease, u gpufeed.Unit) ([]byte, error) {
	body, wav, err := lease.FetchDecrypt(ctx)
	if err != nil {
		return nil, err
	}
	pcm, err := gpufeed.PCM(body, u.Samples, wav)
	if err != nil {
		return nil, err
	}
	if err = ctx.Err(); err != nil {
		return nil, err
	}
	if _, checked := lease.(CheckedLease); checked {
		return pcm, ctx.Err()
	}
	if err = lease.Authorize(ctx); err != nil {
		return nil, err
	}
	return pcm, ctx.Err()
}

func attempt[L Lease](ctx context.Context, src Source[L], u gpufeed.Unit, c clock.Clock, events chan<- event) {
	end := event{id: u.ID}
	defer func() { events <- end }()
	leaseCtx, claimed, err := src.Claim(ctx, u)
	var lease Lease = claimed
	if err != nil {
		end.err = err
		return
	}
	defer lease.Release()
	pcm, err := prepare(leaseCtx, lease, u)
	if err != nil {
		end.err = err
		return
	}
	req := newRequest(leaseCtx, u.ID, pcm, lease)
	defer req.lose()
	send := make(chan *slot)
	events <- event{id: u.ID, req: req, send: send, lost: leaseCtx.Done(), at: c.Now()}
	select {
	case <-leaseCtx.Done():
		end.err = leaseCtx.Err()
	case t, ok := <-send:
		if !ok {
			end.err = context.DeadlineExceeded
			return
		}
		end.slot = t
		if checked, ok := lease.(CheckedLease); ok {
			req.err = checked.Authorize(leaseCtx)
			if req.err == nil {
				req.err = req.check()
			}
		}
		close(req.ready)
		<-req.done
		end.err = req.err
		if errors.Is(end.err, ErrInference) && leaseCtx.Err() == nil {
			if reporter, ok := lease.(interface{ Fail(context.Context) error }); ok {
				end.err = errors.Join(end.err, reporter.Fail(leaseCtx))
			}
		}
		if end.err == nil {
			end.err = leaseCtx.Err()
		}
		if end.err == nil {
			end.err = lease.Publish(leaseCtx, req.reply)
		}
	}
}

type pool struct {
	feed    *gpufeed.Feed
	waiting map[uint64]event
	idle    []Client
	stats   Stats
}

func (p *pool) receive(e event) {
	if e.send != nil {
		p.waiting[e.id] = e
		p.feed.Ready(e.id, e.req.pcm, e.at)
		return
	}
	delete(p.waiting, e.id)
	p.feed.Finish(e.id)
	if e.slot != nil {
		e.slot.remaining--
		if e.slot.remaining == 0 {
			p.release(e.slot)
		}
	}
	if e.err != nil {
		p.stats.Dropped++
	} else {
		p.stats.Published++
	}
}

func (p *pool) release(s *slot) {
	p.feed.ReleaseSlot(s.retire)
	if s.retire {
		p.stats.Retired++
	} else {
		p.idle = append(p.idle, s.client)
	}
	p.stats.Busy += s.busy
	p.stats.Empty += s.wait
	p.stats.IPC += s.elapsed - s.busy - s.wait
}

func (s *slot) run(batch []*request, c clock.Clock) {
	start := c.Now()
	for _, r := range batch {
		<-r.ready
	}
	s.retire = s.client.exchange(batch)
	s.elapsed = c.Now().Sub(start)
	for _, r := range batch {
		s.busy += r.reply.Busy
		s.wait += r.reply.Wait
	}
	for _, r := range batch {
		close(r.done)
	}
}

func (p *pool) dispatch(now time.Time, c clock.Clock, wg *sync.WaitGroup) time.Duration {
	for {
		id, wake := p.feed.Expired(now)
		if id != 0 {
			e := p.waiting[id]
			close(e.send)
			// Keep this owner's credit until the lease is released.
			p.feed.Ready(id, nil, now)
			continue
		}
		ids := p.feed.Take(now)
		if len(ids) == 0 {
			return wake
		}
		n := len(p.idle) - 1
		s := &slot{client: p.idle[n]}
		p.idle = p.idle[:n]
		var batch []*request
		for _, unit := range ids {
			e := p.waiting[unit]
			delete(p.waiting, unit)
			select {
			case e.send <- s:
				batch = append(batch, e.req)
			case <-e.lost: // The terminal event still releases this owner.
			}
		}
		s.remaining = len(batch)
		if len(batch) == 0 {
			p.release(s)
			continue
		}
		wg.Go(func() { s.run(batch, c) })
	}
}

// Run prepares claims concurrently and gives the next eligible unit to any
// free consumer. A lost lease never frees a running slot before drain.
func Run[L Lease](ctx context.Context, src Source[L], units []gpufeed.Unit, clients []Client, limits gpufeed.Limits, c clock.Clock) (Stats, error) {
	feed, err := gpufeed.New(units, len(clients), limits)
	if err != nil {
		return Stats{}, err
	}
	p := pool{feed: feed, waiting: make(map[uint64]event), idle: append([]Client(nil), clients...)}
	events := make(chan event, 2*len(clients)*(limits.AheadPerConsumer+limits.BatchSize))
	runCtx, stop := context.WithCancel(ctx)
	var wg sync.WaitGroup
	defer wg.Wait()
	defer stop()
	start := c.Now()
	for !feed.Done() {
		if ctx.Err() != nil {
			return p.stats, ctx.Err()
		}
		// Coalesce only already-delivered readiness. Never wait for a full batch.
		for range len(events) {
			p.receive(<-events)
		}
		if feed.Done() {
			break
		}
		if p.stats.Retired == len(clients) {
			return p.stats, errors.New("no healthy consumers")
		}
		wake := p.dispatch(c.Now(), c, &wg)
		// Integrate free slots only while no eligible work can be assigned.
		idle, since := len(p.idle), c.Now()
		for {
			u, ok := feed.Claim()
			if !ok {
				break
			}
			wg.Go(func() { attempt(runCtx, src, u, c, events) })
		}
		select {
		case e := <-events:
			p.receive(e)
		case <-c.After(wake):
		case <-ctx.Done():
			return p.stats, ctx.Err()
		}
		p.stats.Empty += time.Duration(idle) * c.Now().Sub(since)
	}
	p.stats.Elapsed = c.Now().Sub(start)
	return p.stats, nil
}
