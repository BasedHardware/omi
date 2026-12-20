// Package gpuipc holds one socket until every unit settles or the transport retires.
package gpuipc

import (
	"context"
	"errors"
	"io"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gpufeed"
)

// One attempt owns each request. The socket owner borrows it from dispatch
// through the last terminal frame, including any crossed cancellation writes.
type request struct {
	id          uint64
	pcm         []byte
	delay       uint32
	hints       *gpufeed.Dispatch
	check       func() error
	watch       func(func()) func() bool
	lost        func() error
	lose        context.CancelFunc
	reply       Reply
	err         error
	ready, done chan struct{}
}

func newRequest(parent context.Context, id uint64, pcm []byte, lease Lease) *request {
	ctx, lose := context.WithCancel(parent)
	r := &request{id: id, pcm: pcm, lose: lose, lost: ctx.Err, ready: make(chan struct{}), done: make(chan struct{})}
	r.watch = func(f func()) func() bool { return context.AfterFunc(ctx, f) }
	if l, ok := lease.(CheckedLease); ok {
		hints := l.Dispatch()
		r.hints = &hints
		r.check = func() error { return l.RecheckGPU(ctx) }
	}
	return r
}

// exchange takes only granted requests. Announce the exact count before
// sending any PCM. No control writer can interleave with those data frames.
func (c Client) exchange(batch []*request) bool {
	defer func() {
		for _, r := range batch {
			r.lose()
		}
	}()
	active := make([]*request, 0, len(batch))
	for _, r := range batch {
		if r.err == nil {
			r.err = r.lost()
		}
		if r.err == nil {
			active = append(active, r)
		}
	}
	if len(active) == 0 {
		return false
	}
	err := c.sendFlight(active)
	if err == nil {
		err = c.drainFlight(active)
	}
	for _, r := range active {
		if lost := r.lost(); lost != nil {
			r.err = lost
		} else if err != nil && r.err == nil && r.reply.Result == nil {
			r.err = err
		}
	}
	return err != nil
}

func (c Client) sendFlight(batch []*request) error {
	if err := c.Conn.SetDeadline(c.Clock.Now().Add(2 * time.Minute)); err != nil {
		return err
	}
	if len(batch) > 1 {
		if err := writeFrame(c.Conn, flightStart, uint64(len(batch)), nil, 0); err != nil {
			return err
		}
	}
	for _, r := range batch {
		var err error
		if r.hints != nil {
			err = c.writeChecked(r.id, r.pcm, *r.hints)
		} else {
			err = writeFrame(c.Conn, work, r.id, r.pcm, r.delay)
		}
		if err != nil {
			return err
		}
	}
	return nil
}

func (c Client) drainFlight(batch []*request) error {
	var mu sync.Mutex
	var sendErr error
	var wg sync.WaitGroup
	var stops []func() bool
	for _, r := range batch {
		wg.Add(1)
		stops = append(stops, r.watch(func() {
			defer wg.Done()
			mu.Lock()
			defer mu.Unlock()
			sendErr = errors.Join(sendErr, writeFrame(c.Conn, cancel, r.id, nil, 0))
		}))
	}
	grant := func(r *request) error {
		if r.lost() != nil || r.check() != nil {
			r.lose() // CANCEL is the negative answer.
			return nil
		}
		mu.Lock()
		defer mu.Unlock()
		if r.lost() != nil {
			return nil
		}
		return writeFrame(c.Conn, granted, r.id, nil, 0)
	}
	err := readFlight(c.Conn, batch, grant)
	for _, stop := range stops {
		if stop() {
			wg.Done()
		}
	}
	wg.Wait()
	return errors.Join(err, sendErr)
}

// Rechecks can concern any unfinished unit. Terminals must follow the wire
// order, even when the pipeline returned failures ahead of earlier successes.
func readFlight(in io.Reader, batch []*request, grant func(*request) error) error {
	pending := make(map[uint64]*request, len(batch))
	for _, r := range batch {
		pending[r.id] = r
	}
	for len(batch) > 0 {
		kind, id, size, err := readHeader(in)
		if err != nil {
			return err
		}
		r := pending[id]
		if kind == recheck && size == 0 && r != nil && r.check != nil {
			if err = grant(r); err != nil {
				return err
			}
			continue
		}
		if r != batch[0] {
			return errors.New("invalid reply order")
		}
		// A batch-wide CUDA failure cannot identify the offending member.
		// Treat it as an ambiguous transport loss for the pending leases.
		if kind == fatal && len(pending) > 1 {
			return errors.New("fatal inference flight")
		}
		var retire bool
		r.reply, retire, r.err = terminalReply(in, kind, size)
		if retire {
			return errors.New("consumer retired during flight")
		}
		delete(pending, id)
		batch = batch[1:]
	}
	return nil
}
