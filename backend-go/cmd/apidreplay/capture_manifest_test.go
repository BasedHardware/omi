package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestCaptureManifest(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "capture-manifest"), func(_ *testing.T, e env) apix.Unit {
		store := synchttp.Fenced[*docstore.Tx]{Ops: syncstore.New[*docstore.Tx](docstore.Doc),
			Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
				return e.Docs.FencedRead(ctx, c, c.Tenant(), fn)
			}}
		return synchttp.CaptureManifestUnit(synchttp.Ports{Store: store, Clock: e.Clock, Cache: captureCache(e), Secret: []byte(e.Variables["SYNC_CONTENT_ID_SECRET"]), LeaseServing: captureconfig.ReadLeases(func(k string) (string, bool) { v, ok := e.Variables[k]; return v, ok }).Serving}, true)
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
