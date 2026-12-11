package main

import (
	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountGoals(b *builder) (apix.Unit, error) {
	var cache goalstore.Invalidator
	if b.Redis != nil {
		tasks := actionitemstore.New(b.Docs, b.Redis, nil, b.Clock, actionitemstore.Config{})
		cache = tasks.Invalidator()
	}
	return goals.Unit(goalstore.New(b.Docs, b.Clock, uuid.NewString, cache))
}
