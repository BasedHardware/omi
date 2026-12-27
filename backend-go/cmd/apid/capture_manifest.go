package main

import (
	"cmp"
	"context"
	"errors"
	"os"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (b *batch) captureManifest() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.CaptureManifestUnit(synchttp.Ports{}, false), nil
	}
	secret := cmp.Or(os.Getenv("SYNC_CONTENT_ID_SECRET"), os.Getenv("ENCRYPTION_SECRET"))
	if secret == "" || b.redis == nil {
		return apix.Unit{}, errors.New("capture manifest needs signing key and Redis")
	}
	stage, err := syncStage()
	store := synchttp.Fenced[*docstore.Tx]{Ops: syncstore.New[*docstore.Tx](docstore.Doc),
		Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			return b.docs.FencedRead(ctx, c, c.Tenant(), fn)
		}}
	return synchttp.CaptureManifestUnit(synchttp.Ports{Store: store, Cache: b.pollCache(stage), Clock: clock.System{}, Secret: []byte(secret), LeaseServing: captureconfig.ReadLeases(os.LookupEnv).Serving}, err == nil), nil
}
