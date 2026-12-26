package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestCaptureManifest(t *testing.T) {
	replay(t, "testdata/capture-manifest", func(_ *testing.T, e env) apix.Unit {
		store := synchttp.Fenced[*docstore.Tx]{Ops: syncstore.New[*docstore.Tx](docstore.Doc),
			Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
				return e.Docs.FencedRead(ctx, c, c.Tenant(), fn)
			}}
		return synchttp.CaptureManifestUnit(synchttp.Ports{Store: store, Clock: e.Clock, Cache: captureCache(e), Secret: []byte("synthetic-capture-manifest-key-0123456789")}, true)
	})
}

func captureCache(e env) synchttp.RedisCache {
	return synchttp.RedisCache{Eval: func(ctx context.Context, c apix.Call, script, key string, args ...string) (int64, error) {
		if err := c.Err(); err != nil {
			return 0, err
		}
		v, err := e.Redis.Do(ctx, append([]string{"EVAL", script, "1", key}, args...)...)
		return v.Int, err
	}}
}
