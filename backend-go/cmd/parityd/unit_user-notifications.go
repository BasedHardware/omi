package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountUserNotifications(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	store := usernotificationstore.New(k.Docs)
	activity := usernotificationstore.NewActivity(store, k.Redis, k.Clock, k.Log)
	unit := usernotifications.Unit(store, store, activity)
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
