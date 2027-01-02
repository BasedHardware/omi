package redistest_test

import (
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/lostreply"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestOpenDatabaseReselectsAfterLostReply(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	zero := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "redistest:activity:")
	marker := key + ":marker"
	addr, lost := lostreply.Proxy(t, os.Getenv(redistest.AddrEnv), marker)
	db := redistest.OpenDatabase(t, func(name string) string {
		if name == redistest.AddrEnv {
			return addr
		}
		return os.Getenv(name)
	}, "1")

	if _, err := db.Do(ctx, "SET", key, "1", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if _, ok, err := zero.Get(ctx, key); err != nil || ok {
		t.Fatalf("activity in database 0: present=%v err=%v", ok, err)
	}
	if _, err := db.Do(ctx, "SET", marker, "1", "EX", "60"); err == nil || lost() != 1 {
		t.Fatalf("expected one lost marker reply: lost=%d err=%v", lost(), err)
	}
	for _, k := range []string{key, marker} {
		if value, ok, err := db.Get(ctx, k); err != nil || !ok || value != "1" {
			t.Errorf("after reconnect GET %q: value=%q present=%v err=%v", k, value, ok, err)
		}
	}
}
