package chatread

import (
	"context"
	"errors"
	"os"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type cache struct {
	get func(context.Context, string) (string, bool, error)
	ttl func(context.Context, string) (int64, error)
	set func(context.Context, string, string, int64) error
}

func (r cache) Lookup(ctx context.Context, _ apix.Call, key string) (string, int64, error) {
	url, found, err := r.get(ctx, key)
	if !found || err != nil {
		return "", 0, err
	}
	ttl, err := r.ttl(ctx, key)
	return url, ttl, err
}
func (r cache) Save(ctx context.Context, _ apix.Call, key, url string, ttl int64) error {
	return r.set(ctx, key, url, ttl)
}

func TestThumbnailCache(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "alice"}})
	bucket := redistest.Unique(t, "files")
	key := "urls:chat_files/" + bucket + "/alice/thumb"
	calls := 0
	p := Ports{Bucket: bucket, Sign: func(context.Context, apix.Call, string) (string, error) { calls++; return "signed", nil }, Cache: cache{
		get: redis.Get,
		ttl: func(ctx context.Context, k string) (int64, error) {
			v, err := redis.Do(ctx, "TTL", k)
			return v.Int, err
		},
		set: func(ctx context.Context, k, url string, ttl int64) error {
			_, err := redis.Do(ctx, "SET", k, url, "EX", strconv.FormatInt(ttl, 10))
			return err
		},
	}}
	if err := p.Cache.Save(ctx, call, key, "stale", 600); err != nil {
		t.Fatal(err)
	}
	for _, v := range []string{"alice/thumb", "https://storage.googleapis.com/" + bucket + "/alice/thumb?old=1", "https://" + bucket + ".storage.googleapis.com/alice%2Fthumb"} {
		if got := p.sign(ctx, call, v); got != "signed" {
			t.Fatalf("%s: %s", v, got)
		}
	}
	_, ttl, err := p.Cache.Lookup(ctx, call, key)
	if err != nil || ttl < 518390 || ttl > 518399 || calls != 1 {
		t.Fatalf("ttl %d calls %d err %v", ttl, calls, err)
	}
}

func TestThumbnailOwner(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "alice"}})
	p := Ports{Bucket: "files", Sign: func(_ context.Context, _ apix.Call, path string) (string, error) {
		if path != "alice/error" {
			t.Errorf("signed %s", path)
		}
		return "", errors.New("signing failed")
	}}
	for _, v := range []string{"alice/error", "bob/thumb", "alice/../x", "alice//foo", "https://storage.googleapis.com/files/alice/%2e%2e/x", "https://files.storage.googleapis.com/bob/thumb", "alice/\\x", "alice/\x00foo"} {
		if got := p.sign(ctx, call, v); got != "" {
			t.Errorf("unexpected thumbnail %s", got)
		}
	}
	const external = "https://example.org/image"
	if got := p.sign(ctx, call, external); got != external {
		t.Fatal(got)
	}
}
