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

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/cmd/internal/playbackwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/cloudtasks"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type audioClients struct {
	receiptPacks *syncstore.Receipts
	playback     synchttp.AudioPorts
}

func (b *batch) openAudioClients(ctx context.Context, names []string) (bool, error) {
	flags, err := b.openReceiptUnits(ctx, names)
	if err != nil {
		return false, err
	}
	urls := slices.Contains(names, synchttp.AudioURLsName) || slices.Contains(names, synchttp.AudioFileName)
	if !urls && !slices.Contains(names, synchttp.PrecacheName) {
		return flags, nil
	}
	if os.Getenv("OMI_FLAGS_FIRESTORE_PROJECT") == "" {
		return false, errors.New("playback requires OMI_FLAGS_FIRESTORE_PROJECT")
	}
	demand, cache := playbackwire.PlaybackModes(os.Getenv)
	if err = b.openPlayback(ctx, demand); err != nil {
		return false, err
	}
	if urls {
		err = b.openArtifacts(ctx, cache)
	}
	return true, err
}

func (b *batch) configurePlaybackHistory() {
	if b.playback.Row != nil {
		b.playback.History = playbackwire.History(b.docs, b.playback.Clock, syncreceipts.Gate{Snapshot: b.flags.Snapshot}, os.Getenv("MARKETPLACE_APP_REVIEWERS"))
	}
}

func (b *batch) precache() (apix.Unit, error) {
	return synchttp.PrecacheUnit(b.playback), nil
}

func (b *batch) openPlayback(ctx context.Context, demand bool) error {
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
	b.playback = synchttp.AudioPorts{RecordingCuts: playback.RecordingCuts, CloseFastPath: captureconfig.DefaultOn(os.Getenv("PUSHER_RECORD_CLOSE_FAST_PATH_ENABLED")), Row: syncstore.PlaybackRow(b.docs, playbackwire.Allows, b.observeDamage), Dispatch: dispatcher.Dispatch, Clock: clock.System{}, Demand: demand}
	return nil
}

func (b *batch) audioURLs() (apix.Unit, error) {
	return synchttp.AudioURLsUnit(b.playback), nil
}

func (b *batch) openArtifacts(ctx context.Context, cache bool) error {
	bucket := strings.TrimSpace(os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC"))
	if b.redis == nil || bucket == "" {
		return errors.New("playback polling requires Redis and private storage")
	}
	storageOpts := []option.ClientOption{option.WithScopes(gcs.DevstorageReadOnlyScope)}
	if b.primary.Emulator != "" {
		storageOpts = []option.ClientOption{option.WithoutAuthentication(), option.WithEndpoint("http://127.0.0.1:1/storage/v1/")}
	}
	objects, err := gcs.NewService(ctx, storageOpts...)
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
	if cache {
		if value, e := strconv.ParseFloat(cmp.Or(os.Getenv("AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT"), "0"), 64); e == nil {
			stage = cmp.Or(strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE"))), "local")
			regional = value
		}
	}
	b.playback.Encode = syncstore.PlaybackJSON
	b.playback.Artifacts = syncstore.Artifacts{
		Docs: b.docs, RegionalStage: stage, Objects: objects.Objects, Redis: b.redis, Bucket: bucket, Derived: strings.TrimSpace(os.Getenv("BUCKET_AUDIO_DERIVED")), RegionalPercent: regional, Clock: clock.System{},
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
