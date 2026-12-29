package redisx

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"time"
)

// Message is one published payload and the channel it was published on.
type Message struct{ Channel, Payload string }

// Subscription is one dedicated connection subscribed to one channel or one pattern. Messages
// delivers each published message in order; Done closes when the connection ends, and Err then says why.
// Close releases the connection. It is safe to Close from any goroutine, more than once.
type Subscription struct {
	cn      *conn
	msgs    chan Message
	done    chan struct{}
	closing chan struct{}
	err     error // Written once before done closes.
	once    sync.Once
	release func()
	// closeFailures is the client's counter.
	closeFailures *atomic.Int64
}

// Subscribe opens a dedicated connection, subscribes it to channel and waits under ctx for the
// server's confirmation, so a message published after Subscribe returns is never missed. A
// confirmation that does not arrive in time is a KindTransient "subscribe_ack" error; a failed
// dial or write is KindTransient with its own code.
func (c *Client) Subscribe(ctx context.Context, channel string) (*Subscription, error) {
	return c.subscribe(ctx, "subscribe", channel)
}

// PSubscribe is Subscribe for a glob pattern (PSUBSCRIBE): one connection receives every
// channel the pattern matches, and each Message names its channel.
func (c *Client) PSubscribe(ctx context.Context, pattern string) (*Subscription, error) {
	return c.subscribe(ctx, "psubscribe", pattern)
}

// subscribe runs SUBSCRIBE or PSUBSCRIBE (kind, lower case) for target.
func (c *Client) subscribe(ctx context.Context, kind, target string) (*Subscription, error) {
	if err := ctx.Err(); err != nil {
		return nil, &CallError{Kind: KindTransient, Code: "cancelled", cause: err}
	}
	ctx, cancel := context.WithTimeout(ctx, c.cfg.CallTimeout)
	defer cancel()
	select {
	case c.subs <- struct{}{}:
	case <-ctx.Done():
		return nil, &CallError{Kind: KindTransient, Code: "subscription_wait", cause: ctx.Err()}
	case <-c.closed:
		return nil, &CallError{Kind: KindTransient, Code: "closed"}
	}
	release := func() { <-c.subs }
	select {
	case <-c.closed:
		release()
		return nil, &CallError{Kind: KindTransient, Code: "closed"}
	default:
	}
	cn, err := c.dial(ctx)
	if err != nil {
		release()
		return nil, err
	}
	fail := func(err error) (*Subscription, error) {
		release()
		return nil, errors.Join(err, cn.nc.Close())
	}
	v, err := roundTrip(ctx, cn, []string{kind, target})
	if err != nil {
		if errors.Is(err, context.DeadlineExceeded) {
			return fail(&CallError{Kind: KindTransient, Code: "subscribe_ack", cause: err})
		}
		return fail(transient("io", err))
	}
	if len(v.Items) != 3 || v.Items[0].Str != kind || v.Items[1].Str != target {
		return fail(unexpected())
	}
	// The reader below waits without a deadline; Close ends it.
	if err := cn.nc.SetDeadline(time.Time{}); err != nil {
		return fail(transient("io", err))
	}
	s := &Subscription{
		cn: cn, msgs: make(chan Message, 16), done: make(chan struct{}), closing: make(chan struct{}), release: release,
		closeFailures: &c.closeFailures,
	}
	go s.read(kind, target)
	return s, nil
}

func (s *Subscription) read(kind, target string) {
	defer close(s.done)
	for {
		v, err := decode(s.cn.r, 0)
		if err != nil {
			select {
			case <-s.closing:
				s.err = &CallError{Kind: KindTransient, Code: "closed"}
			default:
				s.err = transient("io", err)
			}
			return
		}
		// Only a message for this channel or pattern is delivered; other pushes are
		// acknowledgements.
		var m Message
		switch {
		case kind == "subscribe" && len(v.Items) == 3 && v.Items[0].Str == "message" && v.Items[1].Str == target:
			m = Message{target, v.Items[2].Str}
		case kind == "psubscribe" && len(v.Items) == 4 && v.Items[0].Str == "pmessage" && v.Items[1].Str == target:
			m = Message{v.Items[2].Str, v.Items[3].Str}
		default:
			continue
		}
		select {
		case s.msgs <- m:
		case <-s.closing:
			s.err = &CallError{Kind: KindTransient, Code: "closed"}
			return
		}
	}
}

// Messages delivers published messages. It is never closed: select on Done as well.
func (s *Subscription) Messages() <-chan Message { return s.msgs }

// Done closes when the connection has ended, by Close or by a transport failure.
func (s *Subscription) Done() <-chan struct{} { return s.done }

// Err is why the connection ended. It is valid only after Done closes.
func (s *Subscription) Err() error { return s.err }

// Close ends the subscription and frees its connection slot once its reader has stopped. A
// failed socket close is counted in the client's CloseFailures, as for pooled connections.
func (s *Subscription) Close() {
	s.once.Do(func() {
		close(s.closing)
		if err := s.cn.nc.Close(); err != nil {
			s.closeFailures.Add(1)
		}
		<-s.done
		s.release()
	})
}
