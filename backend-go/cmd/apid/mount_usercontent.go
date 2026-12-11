package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountUserContent(b *builder) (apix.Unit, error) {
	store := usercontentstore.New(b.Docs, b.Redis, b.Clock, nil)
	return usercontent.Unit(store.Ports(), b.Clock), nil
}
