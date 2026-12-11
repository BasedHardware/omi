package main

import (
	"github.com/BasedHardware/omi/backend-go/cmd/internal/staging"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountDeveloper(b *builder) (apix.Unit, error) {
	secret, _ := b.Env("ENCRYPTION_SECRET")
	cursor, _ := b.Env("MEMORY_V3_CURSOR_SECRET")
	return staging.Developer(b.Docs, b.Redis, b.Clock, secret, cursor)
}
