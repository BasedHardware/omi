package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountUserContent(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	store := usercontentstore.New(k.Docs, k.Redis, k.Clock, k.IDs.UUID)
	return k.Serve(usercontent.Unit(store.Ports(), k.Clock), apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
