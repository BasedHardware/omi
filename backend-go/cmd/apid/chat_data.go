package main

import (
	"os"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) chatData() (apix.Unit, error) {
	thumbs := &chatsessionstore.Thumbnails{Bucket: os.Getenv("BUCKET_CHAT_FILES")}
	if b.redis != nil {
		thumbs.Cache = chatsessionstore.RedisURLCache{Redis: b.redis}
	}
	codec := crypt.New(b.secret)
	store := chatsessionstore.New(b.docs, clock.System{}, uuid.NewString, &codec).WithThumbnails(thumbs).WithDeviceResults(b.redis)
	return chatsessions.Mobile(store), nil
}
