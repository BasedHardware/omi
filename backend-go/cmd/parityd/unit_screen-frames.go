package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountScreenframes(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	store := screenframestore.Store{Docs: k.Docs, Clock: k.Clock}
	unit := screenframes.Unit(screenframes.Ports{
		Activity: store, Requests: store, Promotions: store, Screenshots: store,
		Objects: screenframestore.NewMemoryObjects(k.Clock), NewID: k.IDs.UUID,
		Bucket: "based-hardware-dev-screen-frames",
	})
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
