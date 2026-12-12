package gpuipc

import (
	"context"
	"errors"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Source binds a candidate to an attempt. Claim returns a child of ctx that
// is canceled on lease loss. Production adapters must guard each operation,
// bound fetches before allocation, and fence Publish atomically with ownership.
type Source interface {
	Claim(context.Context, gpufeed.Unit) (context.Context, Lease, error)
}

// Lease is private to one attempt. Authorize must stay valid until context
// cancellation or MaxAge. It cannot replace per-model funding checks.
type Lease interface {
	FetchDecrypt(context.Context) (body []byte, wav bool, err error)
	Authorize(context.Context) error
	Publish(context.Context, Reply) error
	Release()
}

// Stats measures aggregate slot time across the whole finite replay.
type Stats struct {
	Published, Dropped, Retired int
	Busy, Empty, IPC, Elapsed   time.Duration
}

type ticket struct {
	client Client
	pcm    []byte
}

type event struct {
	id      uint64
	pcm     []byte
	send    chan ticket
	lost    <-chan struct{}
	at      time.Time
	client  *Client
	retire  bool
	reply   Reply
	elapsed time.Duration
	err     error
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
	if err = lease.Authorize(ctx); err != nil {
		return nil, err
	}
	return pcm, ctx.Err()
}

func attempt(ctx context.Context, src Source, u gpufeed.Unit, c clock.Clock, events chan<- event) {
	end := event{id: u.ID}
	defer func() { events <- end }()
	leaseCtx, lease, err := src.Claim(ctx, u)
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
	send := make(chan ticket)
	events <- event{id: u.ID, pcm: pcm, send: send, lost: leaseCtx.Done(), at: c.Now()}
	select {
	case <-leaseCtx.Done():
		end.err = leaseCtx.Err()
	case t, ok := <-send:
		if !ok {
			end.err = context.DeadlineExceeded
			return
		}
		end.client = &t.client
		start := c.Now()
		end.reply, end.retire, end.err = t.client.Infer(leaseCtx, u.ID, t.pcm, 0)
		end.elapsed = c.Now().Sub(start)
		if end.err == nil {
			end.err = leaseCtx.Err()
		}
		if end.err == nil {
			end.err = lease.Publish(leaseCtx, end.reply)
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
		p.feed.Ready(e.id, e.pcm, e.at)
		return
	}
	delete(p.waiting, e.id)
	p.feed.Finish(e.id, e.retire)
	if e.retire {
		p.stats.Retired++
	} else if e.client != nil {
		p.idle = append(p.idle, *e.client)
	}
	if e.err != nil {
		p.stats.Dropped++
		return
	}
	p.stats.Published++
	p.stats.Busy += e.reply.Busy
	p.stats.Empty += e.reply.Wait
	p.stats.IPC += e.elapsed - e.reply.Busy - e.reply.Wait
}

func (p *pool) dispatch(now time.Time) time.Duration {
	for {
		id, wake := p.feed.Expired(now)
		if id != 0 {
			e := p.waiting[id]
			close(e.send)
			// Keep this owner's credit until the lease is released.
			p.feed.Ready(id, nil, now)
			continue
		}
		u, pcm, ok := p.feed.Take(now)
		if !ok {
			return wake
		}
		e := p.waiting[u.ID]
		delete(p.waiting, u.ID)
		n := len(p.idle) - 1
		select {
		case e.send <- ticket{p.idle[n], pcm}:
			p.idle = p.idle[:n]
		case <-e.lost: // Its terminal event will release the reservation.
		}
	}
}

// Run prepares claims concurrently and gives the next eligible unit to any
// free consumer. A lost lease never frees a running slot before drain.
func Run(ctx context.Context, src Source, units []gpufeed.Unit, clients []Client, limits gpufeed.Limits, c clock.Clock) (Stats, error) {
	feed, err := gpufeed.New(units, len(clients), limits)
	if err != nil {
		return Stats{}, err
	}
	p := pool{feed: feed, waiting: make(map[uint64]event), idle: append([]Client(nil), clients...)}
	events := make(chan event, 2*len(clients)*(limits.AheadPerConsumer+1))
	runCtx, stop := context.WithCancel(ctx)
	var wg sync.WaitGroup
	defer wg.Wait()
	defer stop()
	start := c.Now()
	for !feed.Done() {
		if ctx.Err() != nil {
			return p.stats, ctx.Err()
		}
		if p.stats.Retired == len(clients) {
			return p.stats, errors.New("no healthy consumers")
		}
		wake := p.dispatch(c.Now())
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
