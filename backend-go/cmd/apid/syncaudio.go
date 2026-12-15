package main

import (
	"context"
	"errors"
	"net/http"
	"os"
	"strings"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
	"google.golang.org/api/transport"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gcsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncaudio"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func audioMetadata(docs *docstore.Store) synchttp.AudioReader {
	return synchttp.Fenced[*docstore.Tx]{
		Ops: syncstore.New[*docstore.Tx](docstore.Doc),
		Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			return docs.FencedRead(ctx, c, c.Tenant(), fn)
		},
	}
}

// A Firestore emulator must never authorize access to real storage.
type offlineAudio struct{}

func (offlineAudio) Play(context.Context, apix.Call, synchttp.PlaybackRequest) (synchttp.Playback, error) {
	return synchttp.Playback{}, synchttp.ErrUnavailable
}

func (b *batch) syncAudio() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.AudioDeclaration(), nil
	}
	store := audioMetadata(b.docs)
	if b.primary.Emulator != "" {
		return synchttp.AudioUnit(store, offlineAudio{})
	}
	secret := os.Getenv("ENCRYPTION_SECRET")
	if err := crypt.Check(secret); err != nil {
		return apix.Unit{}, err
	}
	bucket := strings.TrimSpace(os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC"))
	email := strings.TrimSpace(os.Getenv("APID_AUDIO_SIGNER_EMAIL"))
	if bucket == "" || email == "" {
		return apix.Unit{}, errors.New("sync audio requires BUCKET_PRIVATE_CLOUD_SYNC and APID_AUDIO_SIGNER_EMAIL")
	}
	sources, cache := []string{bucket}, bucket
	derived := strings.TrimSpace(os.Getenv("BUCKET_AUDIO_DERIVED"))
	if derived != "" && derived != bucket {
		sources = append(sources, derived)
	}
	if strings.EqualFold(os.Getenv("AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED"), "true") {
		if derived == "" || os.Getenv("AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT") != "100" {
			return apix.Unit{}, errors.New("sync audio cannot select a partial regional cache cohort")
		}
		cache = derived
	}
	artifacts := false
	switch os.Getenv("AUDIO_MERGE_DISPATCH_MODE") {
	case "cloud_tasks":
		artifacts = true
	case "", "inline":
	default:
		return apix.Unit{}, errors.New("unknown audio merge mode")
	}
	ctx := context.Background()
	creds, err := transport.Creds(ctx, option.WithScopes(gcs.CloudPlatformScope))
	if err != nil || creds.TokenSource == nil {
		return apix.Unit{}, errors.New("sync audio requires application default credentials")
	}
	service, err := gcs.NewService(ctx, option.WithTokenSource(creds.TokenSource))
	if err != nil {
		return apix.Unit{}, err
	}
	endpoint := func(url string) cloudhttp.Config {
		return cloudhttp.Config{HTTP: http.DefaultClient, BaseURL: url, Timeout: 10 * time.Second}
	}
	signer, err := gcsstore.NewWithIAM(gcsstore.Config{Bucket: cache, Email: email, Clock: clock.System{},
		Endpoint: endpoint("https://storage.googleapis.com"), Token: func(ctx context.Context) (string, error) { return loginToken(ctx, creds.TokenSource) }},
		endpoint("https://iamcredentials.googleapis.com"))
	if err != nil {
		return apix.Unit{}, err
	}
	fence := pushdowner.Store{Docs: b.docs, Clock: clock.System{}}
	return synchttp.AudioUnit(store, &syncaudio.Player{
		Objects: service.Objects, Cache: cache, Sources: sources, Artifacts: artifacts, Store: store, CheckWrite: fence.CheckWrite,
		Sign: signer.SignGET, Codec: crypt.New(secret), Clock: clock.System{},
		NewDecoder: func(rate int) (syncaudio.Decoder, error) { return opusdec.NewOpus(rate) },
	})
}
