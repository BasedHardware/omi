package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountMemories(b *builder) (apix.Unit, error) {
	return memories.Unit(memorystore.New(b.Docs)), nil
}
