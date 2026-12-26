package redisx_test

import (
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func rejected(err error, code string) bool {
	callErr, ok := errors.AsType[*redisx.CallError](err)
	return ok && callErr.Kind == redisx.KindRejected && callErr.Code == code
}

func TestSetEXStoresAValueThatExpires(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "cmdkeys:setex:")
	if err := c.SetEX(t.Context(), key, "first", 90*time.Second); err != nil {
		t.Fatal(err)
	}
	if err := c.SetEX(t.Context(), key, "second", 1500*time.Millisecond); err != nil {
		t.Fatalf("SetEX overwrites: %v", err)
	}
	if v, ok, err := c.Get(t.Context(), key); err != nil || !ok || v != "second" {
		t.Fatalf("value: %q %v %v", v, ok, err)
	}
	// A fraction of a second rounds up, so the key never expires sooner than asked.
	if ttl, exists, expires, err := c.TTL(t.Context(), key); err != nil || !exists || !expires || ttl <= 0 || ttl > 2*time.Second {
		t.Fatalf("ttl after 1.5 s: %v exists=%v expires=%v err=%v", ttl, exists, expires, err)
	}
	for _, ttl := range []time.Duration{0, -time.Second} {
		if err := c.SetEX(t.Context(), key+":never", "x", ttl); !rejected(err, "TTL") {
			t.Fatalf("a non-positive time to live must be refused before the server sees it: %v", err)
		}
	}
	if _, ok, err := c.Get(t.Context(), key+":never"); err != nil || ok {
		t.Fatalf("a refused SetEX stored a value: %v %v", ok, err)
	}
}

func TestSetNXLetsOnlyTheFirstWriterIn(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "cmdkeys:setnx:")
	if set, err := c.SetNX(t.Context(), key, "winner", time.Minute); err != nil || !set {
		t.Fatalf("first writer: %v %v", set, err)
	}
	if set, err := c.SetNX(t.Context(), key, "loser", time.Minute); err != nil || set {
		t.Fatalf("second writer must be told it lost, with no error: %v %v", set, err)
	}
	if v, _, err := c.Get(t.Context(), key); err != nil || v != "winner" {
		t.Fatalf("the loser overwrote the value: %q %v", v, err)
	}
	if ttl, exists, expires, err := c.TTL(t.Context(), key); err != nil || !exists || !expires || ttl > time.Minute || ttl < 50*time.Second {
		t.Fatalf("the winner's time to live: %v %v %v %v", ttl, exists, expires, err)
	}
	if _, err := c.SetNX(t.Context(), key+":never", "x", 0); !rejected(err, "TTL") {
		t.Fatalf("a non-positive time to live must be refused: %v", err)
	}
}

func TestGetDelHandsAOneTimeValueToExactlyOneCaller(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "cmdkeys:getdel:")
	if err := c.SetEX(t.Context(), key, "code\r\n1", time.Minute); err != nil {
		t.Fatal(err)
	}
	if v, ok, err := c.GetDel(t.Context(), key); err != nil || !ok || v != "code\r\n1" {
		t.Fatalf("first read: %q %v %v", v, ok, err)
	}
	if v, ok, err := c.GetDel(t.Context(), key); err != nil || ok || v != "" {
		t.Fatalf("second read must find nothing: %q %v %v", v, ok, err)
	}
	if _, err := c.Do(t.Context(), "SADD", key+":set", "x"); err != nil {
		t.Fatal(err)
	}
	if _, _, err := c.GetDel(t.Context(), key+":set"); !rejected(err, "WRONGTYPE") {
		t.Fatalf("a key of another type: %v", err)
	}
}

func TestDelReportsHowManyKeysExisted(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "cmdkeys:del:")
	for _, suffix := range []string{":a", ":b"} {
		if err := c.SetEX(t.Context(), key+suffix, "x", time.Minute); err != nil {
			t.Fatal(err)
		}
	}
	if n, err := c.Del(t.Context(), key+":a", key+":b", key+":missing"); err != nil || n != 2 {
		t.Fatalf("deleted: %d %v", n, err)
	}
	if n, err := c.Del(t.Context(), key+":a"); err != nil || n != 0 {
		t.Fatalf("deleting an absent key: %d %v", n, err)
	}
	if _, err := c.Del(t.Context()); !rejected(err, "EMPTY") {
		t.Fatalf("no keys: %v", err)
	}
}

func TestIncrCountsFromOneAndExpireBoundsTheCounter(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "cmdkeys:incr:")
	for want := int64(1); want <= 3; want++ {
		if n, err := c.Incr(t.Context(), key); err != nil || n != want {
			t.Fatalf("increment %d: %d %v", want, n, err)
		}
	}
	if ttl, exists, expires, err := c.TTL(t.Context(), key); err != nil || !exists || expires || ttl != 0 {
		t.Fatalf("a new counter has no time to live: %v %v %v %v", ttl, exists, expires, err)
	}
	if set, err := c.Expire(t.Context(), key, 48*time.Hour); err != nil || !set {
		t.Fatalf("expire: %v %v", set, err)
	}
	if ttl, exists, expires, err := c.TTL(t.Context(), key); err != nil || !exists || !expires || ttl > 48*time.Hour || ttl < 47*time.Hour {
		t.Fatalf("ttl: %v %v %v %v", ttl, exists, expires, err)
	}
	if set, err := c.Expire(t.Context(), key+":missing", time.Minute); err != nil || set {
		t.Fatalf("expire on an absent key: %v %v", set, err)
	}
	if _, err := c.Expire(t.Context(), key, 0); !rejected(err, "TTL") {
		t.Fatalf("a non-positive time to live must be refused: %v", err)
	}
	if err := c.SetEX(t.Context(), key+":text", "not a number", time.Minute); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Incr(t.Context(), key+":text"); !rejected(err, "ERR") {
		t.Fatalf("incrementing text: %v", err)
	}
}

func TestTTLTellsAbsentFromPersistentFromExpiring(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "cmdkeys:ttl:")
	if ttl, exists, expires, err := c.TTL(t.Context(), key); err != nil || exists || expires || ttl != 0 {
		t.Fatalf("absent: %v %v %v %v", ttl, exists, expires, err)
	}
	if _, err := c.Do(t.Context(), "SET", key, "forever"); err != nil {
		t.Fatal(err)
	}
	if ttl, exists, expires, err := c.TTL(t.Context(), key); err != nil || !exists || expires || ttl != 0 {
		t.Fatalf("persistent: %v %v %v %v", ttl, exists, expires, err)
	}
	if err := c.SetEX(t.Context(), key, "soon", 30*time.Second); err != nil {
		t.Fatal(err)
	}
	if ttl, exists, expires, err := c.TTL(t.Context(), key); err != nil || !exists || !expires || ttl <= 0 || ttl > 30*time.Second {
		t.Fatalf("expiring: %v %v %v %v", ttl, exists, expires, err)
	}
}

func TestCommandCrossesWriteBuffer(t *testing.T) {
	t.Parallel()
	c := redistest.Open(t, os.Getenv)
	for _, size := range []int{0, 4095, 16384} {
		payload := strings.Repeat("a", size) + "\r\n\x00"
		v, err := c.Do(t.Context(), "ECHO", payload)
		if err != nil || v.Str != payload {
			t.Fatalf("ECHO of %d bytes returned %d bytes: %v", len(payload), len(v.Str), err)
		}
	}
}
