package main

import (
	"context"
	"os"
	"strings"
	"sync"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) heldAudio() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.HeldAudio("", nil), nil
	}
	stage := heldStage()
	bucket := strings.TrimSpace(os.Getenv("BUCKET_BATCH_PIPELINE"))
	secret := os.Getenv("ENCRYPTION_SECRET")
	objects := sync.OnceValues(func() (*gcs.ObjectsService, error) {
		if crypt.Check(secret) != nil || bucket == "" || strings.Contains(bucket, "/") {
			return nil, synchttp.ErrUnavailable
		}
		return syncObjectReader()
	})
	reader := heldwire.NewReader(b.docs, objects, crypt.New(secret), bucket, "batch_pipeline_"+stage)
	return synchttp.HeldAudio(stage, reader), nil
}

func syncObjectReader() (*gcs.ObjectsService, error) {
	if os.Getenv("FIRESTORE_EMULATOR_HOST") != "" {
		return nil, synchttp.ErrUnavailable
	}
	client, err := gcs.NewService(context.Background(), option.WithScopes(gcs.DevstorageReadOnlyScope))
	if err != nil {
		return nil, err
	}
	return client.Objects, nil
}
