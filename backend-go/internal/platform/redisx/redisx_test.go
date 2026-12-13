package redisx_test

import (
	"context"
	"errors"
	"net"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestGetAndSMembersReadWhatRedisHolds(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "redisx:")
	if _, err := c.Do(t.Context(), "SET", key+":s", "true", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if v, ok, err := c.Get(t.Context(), key+":s"); err != nil || !ok || v != "true" {
		t.Fatalf("present key: %q %v %v", v, ok, err)
	}
	if v, ok, err := c.Get(t.Context(), key+":missing"); err != nil || ok || v != "" {
		t.Fatalf("absent key: %q %v %v", v, ok, err)
	}
	if _, err := c.Do(t.Context(), "SADD", key+":set", "b", "a", "a\r\nb"); err != nil {
		t.Fatal(err)
	}
	members, err := c.SMembers(t.Context(), key+":set")
	slices.Sort(members)
	if err != nil || !slices.Equal(members, []string{"a", "a\r\nb", "b"}) {
		t.Fatalf("members: %q %v", members, err)
	}
	if members, err := c.SMembers(t.Context(), key+":none"); err != nil || len(members) != 0 {
		t.Fatalf("absent set: %q %v", members, err)
	}
}

func TestErrorReplyIsRejectedWithoutServerTextAndKeepsTheConnection(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "redisx-secret-key:")
	if _, err := c.Do(t.Context(), "SADD", key, "x"); err != nil {
		t.Fatal(err)
	}
	_, _, err := c.Get(t.Context(), key)
	callErr, ok := errors.AsType[*redisx.CallError](err)
	if !ok || callErr.Kind != redisx.KindRejected || callErr.Code != "WRONGTYPE" {
		t.Fatalf("wrong type: %v", err)
	}
	if strings.Contains(err.Error(), "secret") || strings.Contains(err.Error(), "Operation") {
		t.Fatalf("error carries server text: %q", err.Error())
	}
	if _, ok, err := c.Get(t.Context(), key+":missing"); err != nil || ok {
		t.Fatalf("connection unusable after an error reply: %v", err)
	}
}

func TestWrongPasswordIsRejectedAtConnect(t *testing.T) {
	t.Parallel()
	cfg := redistest.Config(t, os.Getenv)
	if cfg.Password == "" {
		t.Skip("test server has no password")
	}
	cfg.Password = "wrong"
	c, err := redisx.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer closeClient(t, c)
	_, _, err = c.Get(t.Context(), "any")
	if callErr, ok := errors.AsType[*redisx.CallError](err); !ok || callErr.Kind != redisx.KindRejected || callErr.Code != "AUTH" {
		t.Fatalf("wrong password: %v", err)
	}
}

func TestCallerOverMaxActiveWaitsAndGivesUpAtItsDeadline(t *testing.T) {
	t.Parallel()
	cfg := redistest.Config(t, os.Getenv)
	cfg.MaxActive = 1
	c, err := redisx.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer closeClient(t, c)
	blocked := make(chan error, 1)
	empty := redistest.Unique(t, "redisx:empty:")
	go func() {
		_, blockErr := c.Do(t.Context(), "BLPOP", empty, "0.5")
		blocked <- blockErr
	}()
	time.Sleep(100 * time.Millisecond)
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	_, _, err = c.Get(ctx, "any")
	if callErr, ok := errors.AsType[*redisx.CallError](err); !ok || callErr.Code != "pool_wait" || !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("second caller: %v", err)
	}
	if err := <-blocked; err != nil {
		t.Fatalf("first caller: %v", err)
	}
}

// A peer that never answers, or answers garbage, is a broken stream: the call fails as
// transient within its deadline and the connection is not reused.
func TestStalledOrMalformedReplyIsTransientWithinTheDeadline(t *testing.T) {
	t.Parallel()
	for name, reply := range map[string]string{
		"stalled": "", "malformed": "?what\r\n", "oversized": "$999999999\r\n", "unterminated": "$3\r\nabcde",
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			addr, accepted := peer(t, reply)
			c, err := redisx.New(redisx.Config{Addr: addr, CallTimeout: 200 * time.Millisecond})
			if err != nil {
				t.Fatal(err)
			}
			defer closeClient(t, c)
			for range 2 {
				_, _, err := c.Get(t.Context(), "k")
				if name == "stalled" && !errors.Is(err, context.DeadlineExceeded) {
					t.Fatalf("lost deadline: %v", err)
				}
				if callErr, ok := errors.AsType[*redisx.CallError](err); !ok || callErr.Kind != redisx.KindTransient {
					t.Fatalf("%s: %v", name, err)
				}
			}
			for deadline := time.Now().Add(time.Second); accepted.Load() < 2 && time.Now().Before(deadline); {
				time.Sleep(5 * time.Millisecond)
			}
			if n := accepted.Load(); n != 2 {
				t.Fatalf("a broken connection was reused: %d connections for 2 calls", n)
			}
		})
	}
}

// peer accepts connections and writes reply to each after reading a command; it counts the
// connections it accepted.
func peer(t *testing.T, reply string) (string, *atomic.Int32) {
	t.Helper()
	var lc net.ListenConfig
	ln, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	accepted := &atomic.Int32{}
	done := make(chan struct{})
	go func() {
		defer close(done)
		for {
			conn, err := ln.Accept()
			if err != nil {
				return
			}
			accepted.Add(1)
			go func() {
				buf := make([]byte, 64)
				if _, err := conn.Read(buf); err == nil && reply != "" {
					if _, err := conn.Write([]byte(reply)); err != nil {
						return
					}
				}
				<-t.Context().Done()
				if err := conn.Close(); err != nil {
					return
				}
			}()
		}
	}()
	t.Cleanup(func() {
		if err := ln.Close(); err != nil {
			t.Error(err)
		}
		<-done
	})
	return ln.Addr().String(), accepted
}

func closeClient(t *testing.T, c *redisx.Client) {
	t.Helper()
	if err := c.Close(); err != nil {
		t.Error(err)
	}
}

func TestTTLAboveDurationRangeSaturates(t *testing.T) {
	t.Parallel()
	// SetEX rounds the maximum duration up to 9223372037 seconds.
	addr, _ := peer(t, ":9223372037\r\n")
	c, err := redisx.New(redisx.Config{Addr: addr})
	if err != nil {
		t.Fatal(err)
	}
	defer closeClient(t, c)
	ttl, exists, expires, err := c.TTL(t.Context(), "k")
	if err != nil || !exists || !expires || ttl != time.Duration(1<<63-1) {
		t.Fatalf("ttl=%v exists=%v expires=%v err=%v", ttl, exists, expires, err)
	}
}

func TestTemporaryServerErrorsAreTransientWithoutReplay(t *testing.T) {
	t.Parallel()
	for _, code := range []string{"LOADING", "TRYAGAIN", "MASTERDOWN", "CLUSTERDOWN"} {
		t.Run(code, func(t *testing.T) {
			t.Parallel()
			addr, accepted := peer(t, "-"+code+" private details\r\n")
			c, err := redisx.New(redisx.Config{Addr: addr})
			if err != nil {
				t.Fatal(err)
			}
			defer closeClient(t, c)
			_, err = c.Incr(t.Context(), "counter")
			e, ok := errors.AsType[*redisx.CallError](err)
			if !ok || e.Kind != redisx.KindTransient || e.Code != code || strings.Contains(err.Error(), "private") || accepted.Load() != 1 {
				t.Fatalf("temporary failure: %v connections=%d", err, accepted.Load())
			}
		})
	}
}
