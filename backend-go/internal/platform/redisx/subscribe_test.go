package redisx_test

import (
	"context"
	"errors"
	"net"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestSubscribeDeliversMessagesPublishedAfterItReturns(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	channel := redistest.Unique(t, "chan")
	sub, err := client.Subscribe(t.Context(), channel)
	if err != nil {
		t.Fatal(err)
	}
	defer sub.Close()
	for _, want := range []string{"a", "b"} {
		if _, err := client.Do(t.Context(), "PUBLISH", channel, want); err != nil {
			t.Fatal(err)
		}
		select {
		case got := <-sub.Messages():
			if got.Payload != want || got.Channel != channel {
				t.Fatalf("got %q want %q", got, want)
			}
		case <-time.After(5 * time.Second):
			t.Fatal("no message")
		}
	}
	// Another channel's publish is not delivered.
	if _, err := client.Do(t.Context(), "PUBLISH", channel+"x", "c"); err != nil {
		t.Fatal(err)
	}
	select {
	case got := <-sub.Messages():
		t.Fatalf("foreign message %q", got)
	case <-time.After(100 * time.Millisecond):
	}
}

func TestSubscriptionCloseEndsTheReaderAndFreesItsSlot(t *testing.T) {
	cfg := redistest.Config(t, os.Getenv)
	cfg.MaxSubscriptions = 1
	client, err := redisx.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := client.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	channel := redistest.Unique(t, "chan")
	sub, err := client.Subscribe(t.Context(), channel)
	if err != nil {
		t.Fatal(err)
	}
	// The only slot is held: a second subscription waits out its context.
	short, cancel := context.WithTimeout(t.Context(), 50*time.Millisecond)
	defer cancel()
	if _, overErr := client.Subscribe(short, channel); overErr == nil {
		t.Fatal("second subscription over the bound")
	}
	sub.Close()
	select {
	case <-sub.Done():
	default:
		t.Fatal("reader still running after Close")
	}
	sub.Close() // A second Close is a no-op.
	again, againErr := client.Subscribe(t.Context(), channel)
	if againErr != nil {
		t.Fatal(againErr)
	}
	again.Close()
}

func TestSubscribeFailuresAreTransient(t *testing.T) {
	// A server that accepts and never answers: the confirmation times out.
	client, err := redisx.New(redisx.Config{Addr: silentAddr(t)})
	if err != nil {
		t.Fatal(err)
	}
	ack, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	_, err = client.Subscribe(ack, "c")
	if callErr, ok := errors.AsType[*redisx.CallError](err); !ok || callErr.Kind != redisx.KindTransient || callErr.Code != "subscribe_ack" {
		t.Fatalf("silent server: %v", err)
	}

	// Nothing listening: the dial fails.
	client, err = redisx.New(redisx.Config{Addr: closedAddr(t)})
	if err != nil {
		t.Fatal(err)
	}
	_, err = client.Subscribe(t.Context(), "c")
	if callErr, ok := errors.AsType[*redisx.CallError](err); !ok || callErr.Kind != redisx.KindTransient || callErr.Code != "dial" {
		t.Fatalf("closed port: %v", err)
	}
}

// silentAddr is a server that accepts a connection and never answers.
func silentAddr(t *testing.T) string {
	t.Helper()
	var lc net.ListenConfig
	l, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	held := make(chan net.Conn, 1)
	go func() {
		if conn, acceptErr := l.Accept(); acceptErr == nil {
			held <- conn
		}
	}()
	t.Cleanup(func() {
		if closeErr := l.Close(); closeErr != nil {
			t.Error(closeErr)
		}
		select {
		case conn := <-held:
			if closeErr := conn.Close(); closeErr != nil {
				t.Error(closeErr)
			}
		default:
		}
	})
	return l.Addr().String()
}

// closedAddr is an address nothing listens on.
func closedAddr(t *testing.T) string {
	t.Helper()
	var lc net.ListenConfig
	l, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	addr := l.Addr().String()
	if err := l.Close(); err != nil {
		t.Fatal(err)
	}
	return addr
}

func TestPSubscribeNamesTheChannelOfEachMatchingMessage(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	prefix := redistest.Unique(t, "pchan") + ":"
	sub, err := client.PSubscribe(t.Context(), prefix+"*")
	if err != nil {
		t.Fatal(err)
	}
	defer sub.Close()
	for _, channel := range []string{"x" + prefix + "a", prefix + "a", prefix + "b"} {
		if _, err := client.Do(t.Context(), "PUBLISH", channel, "p"); err != nil {
			t.Fatal(err)
		}
	}
	for _, want := range []string{prefix + "a", prefix + "b"} {
		select {
		case got := <-sub.Messages():
			if got != (redisx.Message{Channel: want, Payload: "p"}) {
				t.Fatalf("got %+v want %s", got, want)
			}
		case <-time.After(5 * time.Second):
			t.Fatal("no message")
		}
	}
}
