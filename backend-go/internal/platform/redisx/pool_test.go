package redisx

import (
	"bufio"
	"context"
	"errors"
	"io"
	"net"
	"strings"
	"testing"
	"time"
)

func TestClosedPoolRefusesCallsAndLateReturns(t *testing.T) {
	t.Parallel()
	c, err := New(Config{Addr: "127.0.0.1:0"})
	if err != nil {
		t.Fatal(err)
	}
	// Concurrent shutdown callers must not both close the signal channel.
	start := make(chan struct{})
	done := make(chan error, 16)
	for range cap(done) {
		go func() { <-start; done <- c.Close() }()
	}
	close(start)
	for range cap(done) {
		if err := <-done; err != nil {
			t.Fatal(err)
		}
	}
	for range 64 {
		_, err := c.Do(t.Context(), "PING")
		if e, ok := errors.AsType[*CallError](err); !ok || e.Code != "closed" {
			t.Errorf("call after Close: %v", err)
			break
		}
	}
	for range 64 {
		nc, peer := net.Pipe()
		c.put(&conn{nc: nc})
		if err := peer.Close(); err != nil {
			t.Fatal(err)
		}
		if len(c.idle) != 0 {
			t.Fatal("late return leaked into closed pool")
		}
	}
}

func TestCancelDuringReadReleasesSlot(t *testing.T) {
	t.Parallel()
	c, err := New(Config{Addr: "127.0.0.1:0", MaxActive: 1})
	if err != nil {
		t.Fatal(err)
	}
	nc, peer := net.Pipe()
	t.Cleanup(func() {
		if err := errors.Join(peer.Close(), c.Close()); err != nil {
			t.Error(err)
		}
	})
	c.put(&conn{nc: nc, r: bufio.NewReader(nc), w: bufio.NewWriter(nc)})
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	done := make(chan error, 1)
	go func() {
		_, err := c.Do(ctx, "PING")
		done <- err
	}()
	if _, err := decode(bufio.NewReader(peer), 0); err != nil {
		t.Fatal(err)
	}
	cancel()
	select {
	case err := <-done:
		if !errors.Is(err, context.Canceled) || len(c.slots) != 0 || len(c.idle) != 0 {
			t.Fatalf("cancel: %v slots=%d idle=%d", err, len(c.slots), len(c.idle))
		}
	case <-time.After(time.Second):
		t.Fatal("blocked until call timeout")
	}
}

// cancelOnReply holds a complete reply until the cancellation callback has
// installed its past deadline, mirroring a reply already buffered by the OS.
type cancelOnReply struct {
	net.Conn
	cancel      context.CancelFunc
	interrupted chan struct{}
	failReset   bool
	deadline    time.Time
}

func (c *cancelOnReply) SetDeadline(d time.Time) error {
	if d.IsZero() && c.failReset {
		return net.ErrClosed
	}
	c.deadline = d
	if d.Equal(time.Unix(1, 0)) {
		close(c.interrupted)
	}
	return nil
}

func (c *cancelOnReply) Read(p []byte) (int, error) {
	c.cancel()
	select {
	case <-c.interrupted:
		return copy(p, "+PONG\r\n"), nil
	case <-time.After(time.Second):
		return 0, context.DeadlineExceeded
	}
}

func TestCancelAfterReply(t *testing.T) {
	t.Parallel()
	for _, fail := range []bool{false, true} {
		c, err := New(Config{Addr: "127.0.0.1:0"})
		if err != nil {
			t.Fatal(err)
		}
		ctx, cancel := context.WithCancel(t.Context())
		t.Cleanup(cancel)
		nc, peer := net.Pipe()
		t.Cleanup(func() {
			if closeErr := errors.Join(c.Close(), peer.Close(), nc.Close()); closeErr != nil {
				t.Error(closeErr)
			}
		})
		socket := &cancelOnReply{Conn: nc, cancel: cancel, interrupted: make(chan struct{}), failReset: fail}
		c.put(&conn{nc: socket, r: bufio.NewReader(socket), w: bufio.NewWriter(io.Discard)})
		v, err := c.Do(ctx, "PING")
		if err != nil || v.Str != "PONG" {
			t.Fatalf("reply=%v err=%v", v, err)
		}
		if fail {
			if len(c.idle) != 0 {
				t.Fatal("pooled connection after failed reset")
			}
		} else if len(c.idle) != 1 || !socket.deadline.IsZero() {
			t.Fatalf("idle=%d deadline=%v", len(c.idle), socket.deadline)
		}
	}
}

func TestTransientArrayAlignment(t *testing.T) {
	t.Parallel()
	r := bufio.NewReader(strings.NewReader("*2\r\n*2\r\n-LOADING busy\r\n:1\r\n-ERR rejected\r\n+NEXT\r\n"))
	_, err := decode(r, 0)
	if e, ok := errors.AsType[*CallError](err); !ok || e.Kind != KindTransient || e.Code != "LOADING" {
		t.Fatalf("first error: %v", err)
	}
	if v, err := decode(r, 0); err != nil || v.Str != "NEXT" {
		t.Fatalf("misaligned reply: %v %v", v, err)
	}
}
