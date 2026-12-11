package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountAppsCatalog(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	store := appsstore.New(k.Docs, k.Redis, k.Clock)
	unit := appscatalog.Unit(appscatalog.Ports{
		Catalog: store, Viewer: store, Signals: store, Creators: store,
		Config: appscatalog.Config{ThumbnailBucket: "app-thumbnails"},
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
