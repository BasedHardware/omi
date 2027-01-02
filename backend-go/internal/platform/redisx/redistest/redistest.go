// Package redistest gives a test a client for the Redis server scripts/with-redis.sh runs.
package redistest

import (
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"io"
	"net"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/lostreply"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	// AddrEnv names the variable holding the server's host:port. scripts/with-redis.sh sets it.
	AddrEnv = "REDIS_TEST_ADDR"
	// PasswordEnv names the variable holding the server's password, if any.
	PasswordEnv = "REDIS_TEST_PASSWORD"
	// RequiredEnv names the variable that, when set to 1, turns a missing server from a skip
	// into a failure.
	RequiredEnv = "TEST_REDIS_REQUIRED"
)

// Open returns a client for the test server, closed when the test ends. getenv is the
// test's os.Getenv: configuration is read by the caller, not here. Without a server the test
// is skipped, or fails when RequiredEnv is 1.
func Open(tb testing.TB, getenv func(string) string) *redisx.Client {
	tb.Helper()
	addr := getenv(AddrEnv)
	if addr == "" {
		if getenv(RequiredEnv) == "1" {
			tb.Fatalf("%s is not set and %s=1: this run must not skip Redis tests", AddrEnv, RequiredEnv)
		}
		tb.Skipf("no Redis server: run through scripts/with-redis.sh (make check)")
	}
	client, err := redisx.New(redisx.Config{Addr: addr, Username: "default", Password: getenv(PasswordEnv)})
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if err := client.Close(); err != nil {
			tb.Error(err)
		}
	})
	return client
}

// OpenDatabase is Open on another of the server's databases, for a test of a key that code
// under test does not name by owner. SELECT is connection-local, so a lost reply
// must not send the next command to database 0.
func OpenDatabase(tb testing.TB, getenv func(string) string, number string) *redisx.Client {
	tb.Helper()
	cfg := Config(tb, getenv)
	password := cfg.Password
	cfg.Addr = lostreply.Forward(tb, cfg.Addr, func(server net.Conn) error {
		if err := server.SetDeadline(clock.System{}.Now().Add(2 * time.Second)); err != nil {
			return err
		}
		if password != "" {
			if err := setupCommand(server, "AUTH", password); err != nil {
				return err
			}
		}
		if err := setupCommand(server, "SELECT", number); err != nil {
			return err
		}
		return server.SetDeadline(time.Time{})
	})
	cfg.Password = "" // The forwarder authenticates upstream.
	cfg.MaxActive, cfg.MaxIdle = 1, 1
	client, err := redisx.New(cfg)
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if err := client.Close(); err != nil {
			tb.Error(err)
		}
	})
	if _, err := client.Do(tb.Context(), "PING"); err != nil {
		tb.Fatal(err)
	}
	return client
}

// Both setup commands take one RESP bulk string and must answer +OK.
func setupCommand(server net.Conn, command, arg string) error {
	if _, err := fmt.Fprintf(server, "*2\r\n$%d\r\n%s\r\n$%d\r\n%s\r\n", len(command), command, len(arg), arg); err != nil {
		return err
	}
	var reply [5]byte
	if _, err := io.ReadFull(server, reply[:]); err != nil {
		return err
	}
	if string(reply[:]) != "+OK\r\n" {
		return fmt.Errorf("redis rejected %s", command)
	}
	return nil
}

// Lossy is Open through a proxy that carries out the first command containing match and then
// loses its reply.
func Lossy(tb testing.TB, getenv func(string) string, match string) (client *redisx.Client, lost func() int) {
	tb.Helper()
	return LossyTimes(tb, getenv, match, 1)
}

// LossyTimes is Lossy for the first times commands containing match.
func LossyTimes(tb testing.TB, getenv func(string) string, match string, times int) (client *redisx.Client, lost func() int) {
	tb.Helper()
	cfg := Config(tb, getenv)
	cfg.Addr, lost = lostreply.ProxyTimes(tb, cfg.Addr, match, times)
	client, err := redisx.New(cfg)
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if err := client.Close(); err != nil {
			tb.Error(err)
		}
	})
	return client, lost
}

// Config returns the test server's connection settings, for code under test that builds its
// own client. It skips like Open.
func Config(tb testing.TB, getenv func(string) string) redisx.Config {
	tb.Helper()
	Open(tb, getenv)
	return redisx.Config{Addr: getenv(AddrEnv), Username: "default", Password: getenv(PasswordEnv)}
}

// Unique returns a random identifier, so tests sharing one server never share keys.
func Unique(tb testing.TB, prefix string) string {
	tb.Helper()
	b := make([]byte, 8)
	if _, err := rand.Read(b); err != nil {
		tb.Fatal(err)
	}
	return prefix + hex.EncodeToString(b)
}
