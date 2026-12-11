package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountUserNotifications(b *builder) (apix.Unit, error) {
	store := usernotificationstore.New(b.Docs)
	activity := usernotificationstore.NewActivity(store, b.Redis, b.Clock, b.Log)
	return usernotifications.Unit(store, store, activity), nil
}
