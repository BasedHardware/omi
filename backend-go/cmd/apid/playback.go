package main

import (
	"cmp"
	"context"
	"errors"
	"net/http"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"cloud.google.com/go/compute/metadata"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
	"google.golang.org/api/transport"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/cloudtasks"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type audioClients struct {
	receiptPacks *syncstore.Receipts
	playback     synchttp.AudioPorts
}

func (b *batch) precache() (apix.Unit, error) {
	return synchttp.PrecacheUnit(b.playback), nil
}

func (b *batch) openPlayback(ctx context.Context) error {
	if os.Getenv("AUDIO_MERGE_DISPATCH_MODE") != "cloud_tasks" {
		return errors.New("playback requires Cloud Tasks audio dispatch")
	}
	cfg := cloudtasks.Config{
		Endpoint: cloudhttp.Config{HTTP: http.DefaultClient, BaseURL: "https://cloudtasks.googleapis.com", Timeout: 10 * time.Second},
		Project:  os.Getenv("SYNC_TASKS_PROJECT"), Location: os.Getenv("SYNC_TASKS_LOCATION"), Queue: os.Getenv("AUDIO_MERGE_TASKS_QUEUE"),
		Target: os.Getenv("AUDIO_MERGE_HANDLER_URL"), ServiceAccount: os.Getenv("SYNC_TASKS_INVOKER_SA"),
	}
	if b.primary.Emulator != "" {
		cfg.Endpoint.BaseURL = "http://127.0.0.1:1"
		cfg.Token = func(context.Context) (string, error) { return "", errors.New("task dispatch disabled on emulator") }
	} else {
		creds, err := transport.Creds(context.WithoutCancel(ctx), option.WithScopes("https://www.googleapis.com/auth/cloud-tasks"))
		if err != nil || creds.TokenSource == nil {
			return errors.New("cannot open playback task credentials")
		}
		cfg.Token = func(ctx context.Context) (string, error) {
			if err := ctx.Err(); err != nil {
				return "", err
			}
			token, err := creds.TokenSource.Token()
			if err != nil {
				return "", err
			}
			return token.AccessToken, nil
		}
	}
	dispatcher, err := cloudtasks.New(cfg)
	if err != nil {
		return err
	}
	b.playback = synchttp.AudioPorts{Row: syncstore.PlaybackRow(b.docs, allowsPlayback), Dispatch: dispatcher.Dispatch, Clock: clock.System{}, Demand: strings.EqualFold(strings.TrimSpace(os.Getenv("PLAYBACK_ON_DEMAND_ENABLED")), "true")}
	return nil
}

func allowsPlayback(tx docstore.TenantReadTx, uid string, row map[string]any) (bool, error) {
	allowed, err := disclosure.New(tx, uid).Allowed(row)
	if errors.Is(err, disclosure.ErrPairingUnknown) {
		return false, nil
	}
	return allowed, err
}

func (b *batch) audioURLs() (apix.Unit, error) {
	return synchttp.AudioURLsUnit(b.playback), nil
}

func (b *batch) openArtifacts(ctx context.Context) error {
	if !strings.EqualFold(os.Getenv("PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED"), "false") {
		return errors.New("playback polling requires Python close fast path disabled")
	}
	if b.redis == nil || privateBucket() == "" {
		return errors.New("playback polling requires Redis and private storage")
	}
	objects, err := b.privateStorage(ctx, gcs.DevstorageReadOnlyScope)
	if err != nil {
		return err
	}
	var opts []option.ClientOption
	var email string
	if b.primary.Emulator != "" {
		opts = []option.ClientOption{option.WithoutAuthentication(), option.WithEndpoint("http://127.0.0.1:1/")}
	} else {
		email, err = metadata.EmailWithContext(ctx, "default")
		if err != nil || email == "" {
			return errors.New("cannot open playback signing identity")
		}
	}
	iam, err := iamcredentials.NewService(ctx, opts...)
	if err != nil {
		return err
	}
	regional := float64(0)
	var stage string
	if strings.EqualFold(os.Getenv("AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED"), "true") {
		if value, e := strconv.ParseFloat(cmp.Or(os.Getenv("AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT"), "0"), 64); e == nil {
			stage = cmp.Or(heldStage(), "local")
			regional = value
		}
	}
	b.playback.Encode = syncstore.PlaybackJSON
	b.playback.Artifacts = syncstore.Artifacts{
		Docs: b.docs, RegionalStage: stage, Objects: objects, Redis: b.redis, Bucket: privateBucket(), Derived: strings.TrimSpace(os.Getenv("BUCKET_AUDIO_DERIVED")), RegionalPercent: regional, Clock: clock.System{},
		Recovery: playbackRecovery(),
		Sign: func(ctx context.Context, c apix.Call, bucket, path string) (string, error) {
			if err := c.Err(); err != nil {
				return "", err
			}
			return (speakerstore.GCSObjects{IAM: iam, Bucket: bucket, SignerEmail: email, Clock: clock.System{}}).SignGET(ctx, path, time.Hour)
		},
	}
	return nil
}

func playbackRecovery() bool {
	v, ok := os.LookupEnv("PLAYBACK_MANIFEST_RECOVERY_ENABLED")
	return !ok || strings.EqualFold(strings.TrimSpace(v), "true")
}

func (b *batch) openPlaybackUnits(ctx context.Context, names []string) error {
	artifacts := slices.Contains(names, synchttp.AudioURLsName) || slices.Contains(names, synchttp.AudioFileName)
	if slices.Contains(names, synchttp.PrecacheName) || artifacts {
		if err := b.openPlayback(ctx); err != nil {
			return err
		}
	}
	if artifacts {
		if err := b.openArtifacts(ctx); err != nil {
			return err
		}
	}
	return nil
}

func (b *batch) audioFile() (apix.Unit, error) {
	if b.docs != nil && !b.streamsAvailable() {
		return apix.Unit{}, errors.New("audio download requires the production raw audio service")
	}
	return synchttp.AudioFileUnit(b.playback), nil
}

// Full-mode emulator runs have no sync proxy. They can serve local responses
// but cannot hand off a request. Route mode has a fixed production origin.
func (b *batch) streamsAvailable() bool {
	if b.primary.Emulator != "" {
		return b.mode == ModeFull
	}
	return b.mode == ModeRoutes && os.Getenv("OMI_ENV_STAGE") == "prod" && os.Getenv("FIRESTORE_EMULATOR_HOST") == ""
}

func heldStage() string { return strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE"))) }
