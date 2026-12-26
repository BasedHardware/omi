package desktopstore

import (
	"errors"
	"io"
	"net"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/desktop/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestRedisReadinessWireFailures(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, reply string
		want        rules.ProbeResult
	}{
		{"pong", "+PONG\r\n", rules.ProbeReady},
		{"unexpected-reply", "+not PONG\r\n", rules.ProbeUnexpected},
		{"command-error", "-ERR synthetic private server diagnostic\r\n", rules.ProbeCommand},
		{"acl-permission", "-NOPERM synthetic private server diagnostic\r\n", rules.ProbeCommand},
		{"loading", "-LOADING synthetic private server diagnostic\r\n", rules.ProbeTransport},
		{"auth", "-NOAUTH synthetic private server diagnostic\r\n", rules.ProbeAuth},
		{"transport", "", rules.ProbeTransport},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			redis := scriptedRedis(t, tc.reply)
			probe, err := NewRedisReadiness(redis)
			if err != nil {
				t.Fatal(err)
			}
			call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
			if got := probe.Ping(t.Context(), call); got != tc.want {
				t.Errorf("got probe result %d, want %d", got, tc.want)
			}
		})
	}
}

func scriptedRedis(t *testing.T, reply string) *redisx.Client {
	t.Helper()
	var lc net.ListenConfig
	l, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	redis, err := redisx.New(redisx.Config{Addr: l.Addr().String()})
	if err != nil {
		t.Fatal(err)
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		answerPing(t, l, reply)
	}()
	t.Cleanup(func() {
		if err := errors.Join(redis.Close(), l.Close()); err != nil {
			t.Error(err)
		}
		<-done
	})
	return redis
}

func answerPing(t *testing.T, listener net.Listener, reply string) {
	t.Helper()
	conn, err := listener.Accept()
	if err != nil {
		t.Error(err)
		return
	}
	defer func() {
		if err := conn.Close(); err != nil {
			t.Error(err)
		}
	}()
	const ping = "*1\r\n$4\r\nPING\r\n"
	command := make([]byte, len(ping))
	if _, err := io.ReadFull(conn, command); err != nil || string(command) != ping {
		t.Errorf("Redis got %q, want PING (%v)", command, err)
		return
	}
	if _, err := conn.Write([]byte(reply)); err != nil {
		t.Error(err)
	}
}
