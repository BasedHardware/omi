package main

import (
	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountScreenframes(b *builder) (apix.Unit, error) {
	store := screenframestore.Store{Docs: b.Docs, Clock: b.Clock}
	return screenframes.Unit(screenframes.Ports{
		Activity: store, Requests: store, Promotions: store, Screenshots: store,
		NewID: uuid.NewString,
	}), nil
}
