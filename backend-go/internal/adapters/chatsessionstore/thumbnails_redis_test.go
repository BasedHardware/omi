package chatsessionstore

import (
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// TestRedisURLCacheIsPythons pins redis_db's urls:{key} entries: get_cached_signed_url, its
// TTL read (0 for a key with no expiry), and cache_signed_url's one-second-early expiry.
func TestRedisURLCacheIsPythons(t *testing.T) {
	t.Parallel()
	redis := redistest.Open(t, os.Getenv)
	cache := RedisURLCache{Redis: redis}
	key := redistest.Unique(t, "chat_files/bucket") + "/uid/a.png"
	if url, ttl, err := cache.Get(t.Context(), key); err != nil || url != "" || ttl != 0 {
		t.Fatalf("absent = %q %v %v", url, ttl, err)
	}
	if err := cache.Put(t.Context(), key, "https://signed", signedURLLifetime); err != nil {
		t.Fatal(err)
	}
	url, ttl, err := cache.Get(t.Context(), key)
	if err != nil || url != "https://signed" || ttl > signedURLLifetime-time.Second || ttl < signedURLLifetime-5*time.Second {
		t.Fatalf("cached = %q %v %v", url, ttl, err)
	}
	if _, err := redis.Do(t.Context(), "SET", "urls:"+key, "https://forever"); err != nil {
		t.Fatal(err)
	}
	if url, ttl, err := cache.Get(t.Context(), key); err != nil || url != "https://forever" || ttl != 0 {
		t.Fatalf("no expiry = %q %v %v", url, ttl, err)
	}
}
