package main

import (
	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func mountChatSessions(b *builder) (apix.Unit, error) {
	secret, _ := b.Env("ENCRYPTION_SECRET")
	var codec *crypt.Codec
	if secret != "" {
		if err := crypt.Check(secret); err != nil {
			return apix.Unit{}, err
		}
		configured := crypt.New(secret)
		codec = &configured
	}
	store := chatsessionstore.New(b.Docs, b.Clock, uuid.NewString, codec)
	return chatsessions.Unit(store, store), nil
}
