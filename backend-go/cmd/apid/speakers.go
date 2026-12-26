package main

import (
	"context"
	"os"
	"strings"
	"time"

	"cloud.google.com/go/compute/metadata"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) speakers() (apix.Unit, error) {
	clk := clock.System{}
	store := speakerstore.New(b.docs, true)
	store.Visible = func(row map[string]any, now time.Time) (bool, error) {
		return rowvisible.Visible(row, readmodel.Visibility{Now: now})
	}
	var objects speakerstore.Objects
	if b.docs != nil {
		if bucket := strings.TrimSpace(os.Getenv("BUCKET_SPEECH_PROFILES")); bucket != "" {
			ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
			gcs, err := storage.NewService(ctx)
			if err != nil {
				return apix.Unit{}, err
			}
			iam, err := iamcredentials.NewService(ctx)
			if err != nil {
				return apix.Unit{}, err
			}
			email, err := metadata.EmailWithContext(ctx, "default")
			if err != nil {
				return apix.Unit{}, err
			}
			objects = speakerstore.GCSObjects{Storage: gcs, IAM: iam, Bucket: bucket, SignerEmail: email, Clock: clk}
		}
	}
	return speakers.Mounted(store, speakerstore.NewProfile(objects, b.redis), clk), nil
}
