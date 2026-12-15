package edgestore

import (
	"bytes"
	"io"
	"log/slog"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func quiet() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }

func TestMapCacheRoundTripsBinaryRendersForSevenDays(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	cache := NewMapCache(client, quiet())
	call := apitest.CallForTest(t, "uid-test-1")
	key := redistest.Unique(t, "staticmap:")
	if _, found := cache.Get(t.Context(), call, key); found {
		t.Fatal("a key never written is a hit")
	}
	render := testFile(t, "want_one_dark.png")
	cache.Put(t.Context(), call, key, render)
	got, found := cache.Get(t.Context(), call, key)
	if !found || string(got) != string(render) {
		t.Fatalf("read back %d bytes (found=%v), wrote %d: a PNG must survive the cache byte for byte", len(got), found, len(render))
	}
	ttl, exists, expires, err := client.TTL(t.Context(), key)
	if err != nil || !exists || !expires || ttl <= 6*24*time.Hour || ttl > mapCacheTTL {
		t.Fatalf("ttl = %v (exists=%v expires=%v err=%v); want just under seven days", ttl, exists, expires, err)
	}
}

func TestRenderLockIsHeldByOneRequestUntilReleasedAndExpiresOnItsOwn(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	cache := NewMapCache(client, quiet())
	call := apitest.CallForTest(t, "uid-test-1")
	key := redistest.Unique(t, "staticmap:")
	if got := cache.Lock(t.Context(), call, key); got != edge.LockAcquired {
		t.Fatalf("first Lock = %v, want acquired", got)
	}
	if got := cache.Lock(t.Context(), call, key); got != edge.LockHeld {
		t.Fatalf("second Lock = %v, want held", got)
	}
	// Python's key name, so a Python process and a Go process exclude each other.
	ttl, exists, expires, err := client.TTL(t.Context(), key+":render-lock")
	if err != nil || !exists || !expires || ttl > renderLockTTL {
		t.Fatalf("lock ttl = %v (exists=%v expires=%v err=%v); a crashed holder must not hold it past 30 s", ttl, exists, expires, err)
	}
	cache.Unlock(t.Context(), call, key)
	if got := cache.Lock(t.Context(), call, key); got != edge.LockAcquired {
		t.Fatalf("Lock after Unlock = %v, want acquired", got)
	}
}

func TestAnUnreachableRedisIsAMissAndAnUnavailableLockNeverAnError(t *testing.T) {
	t.Parallel()
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 200 * time.Millisecond, CallTimeout: 200 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := down.Close(); err != nil {
			t.Error(err)
		}
	})
	var logs bytes.Buffer
	cache := NewMapCache(down, slog.New(slog.NewTextHandler(&logs, nil)))
	call := apitest.CallForTest(t, "uid-test-1")
	if _, found := cache.Get(t.Context(), call, "staticmap:any"); found {
		t.Fatal("a failed read is a hit")
	}
	if got := cache.Lock(t.Context(), call, "staticmap:any"); got != edge.LockUnavailable {
		t.Fatalf("Lock on a dead Redis = %v, want unavailable so the caller renders at once", got)
	}
	cache.Put(t.Context(), call, "staticmap:any", []byte("png"))
	if writes := strings.Count(logs.String(), "op=write"); writes != 1 {
		t.Errorf("failed cache fill logged %d writes, want one", writes)
	}
	cache.Unlock(t.Context(), call, "staticmap:any")
}
