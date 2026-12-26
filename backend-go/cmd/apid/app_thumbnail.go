package main

import (
	"crypto/rand"
	"net/http"
	"os"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func (b *batch) appThumbnails() (apix.Unit, error) {
	store := appsstore.Thumbnails{Docs: b.docs, Base: "https://storage.googleapis.com", Bucket: os.Getenv("BUCKET_APP_THUMBNAILS")}
	if b.primary.Emulator == "" && b.docs != nil {
		client, err := cloudhttp.New(cloudhttp.Config{BaseURL: store.Base, HTTP: http.DefaultClient, Timeout: 30 * time.Second})
		if err != nil {
			return apix.Unit{}, err
		}
		store.Client = client
		store.Token = appToken("https://www.googleapis.com/auth/devstorage.read_write")
	}
	return appscatalog.ThumbnailUnit(store, clock.System{}, rand.Read), nil
}
