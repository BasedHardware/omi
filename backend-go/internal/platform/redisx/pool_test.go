package redisx

import (
	"bufio"
	"context"
	"errors"
	"net"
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
