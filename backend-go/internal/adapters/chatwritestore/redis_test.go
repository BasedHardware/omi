package chatwritestore

import (
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestRedisDelivery(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	ctx := t.Context()
	uid := redistest.Unique(t, "chat")
	publish := func(key, value string, ttl time.Duration) error { return client.SetEX(ctx, key, value, ttl) }
	token, err := Share(uid, "", []string{"x"}, publish)
	if err != nil {
		t.Fatal(err)
	}
	raw, found, err := client.Get(ctx, "chat_share:"+token)
	if err != nil || !found || raw != `{"display_name":"Someone","message_ids":["x"],"uid":"`+uid+`"}` {
		t.Fatal(raw, err)
	}
	eval := func(args ...string) (int64, error) { v, e := client.Do(ctx, args...); return v.Int, e }
	marker := "device_tool_inflight:" + uid + ":a"
	if err = publish(marker, "1", time.Minute); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		user string
		ok   bool
	}{{uid + "2", false}, {uid, true}, {uid, false}} {
		ok, e := Submit(tc.user, "a", "{}", eval)
		if e != nil || ok != tc.ok {
			t.Fatal(ok, e)
		}
	}
	if _, exists, e := client.Get(ctx, marker); e != nil || exists {
		t.Fatal("marker was not consumed", e)
	}
}
