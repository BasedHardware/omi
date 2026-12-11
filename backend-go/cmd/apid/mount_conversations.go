package main

import (
	"context"
	"errors"
	"strings"

	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func mountConversations(b *builder) (apix.Unit, error) {
	bucket, _ := b.Env("BUCKET_MEMORIES_RECORDINGS")
	var recordings conversationviews.RecordingObjects
	if bucket = strings.TrimSpace(bucket); bucket != "" && b.Docs != nil {
		cloud, err := storage.NewService(context.Background(), option.WithScopes(storage.DevstorageReadOnlyScope))
		if err != nil {
			return apix.Unit{}, errors.New("conversation recordings storage unavailable")
		}
		recordings = conversationviews.RecordingBucket{Storage: cloud, Bucket: bucket}
	}
	var shares conversationviews.ShareIndex
	if b.Redis != nil {
		shares = b.Redis
	}
	store := conversationviews.New(b.Docs, crypt.New("")).WithMedia(shares, recordings)
	return conversations.Unit(store, b.Clock), nil
}
