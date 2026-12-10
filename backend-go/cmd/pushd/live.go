package main

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// liveConfig is what live mode's adapters need. Names match cmd/workerd and the Python
// pusher's environment.
type liveConfig struct {
	firestoreProject  string
	firestoreDatabase string
	firestoreEmulator string
	privateBucket     string
	encryptionSecret  string
}

// The production project accepts only its named database, as cmd/workerd and
// backend/utils/staging_fence.py require (SCA-6184).
const (
	prodFirestoreProject  = "based-hardware"
	prodFirestoreDatabase = "omi-uc1"
)

func readLiveConfig(lookup lookupEnv) (liveConfig, error) {
	var c liveConfig
	for _, field := range []struct {
		key string
		dst *string
	}{
		{"FIRESTORE_PROJECT", &c.firestoreProject}, {"FIRESTORE_DATABASE_ID", &c.firestoreDatabase},
		{"FIRESTORE_EMULATOR_HOST", &c.firestoreEmulator}, {"BUCKET_PRIVATE_CLOUD_SYNC", &c.privateBucket},
		{"ENCRYPTION_SECRET", &c.encryptionSecret},
	} {
		value, _ := lookup(field.key)
		*field.dst = strings.TrimSpace(value)
	}
	if c.firestoreProject == "" || c.privateBucket == "" {
		return liveConfig{}, errors.New("PUSHD_MODE=live needs FIRESTORE_PROJECT and BUCKET_PRIVATE_CLOUD_SYNC")
	}
	if err := crypt.Check(c.encryptionSecret); err != nil {
		return liveConfig{}, fmt.Errorf("PUSHD_MODE=live needs ENCRYPTION_SECRET: %w", err)
	}
	if c.firestoreDatabase == "(default)" {
		c.firestoreDatabase = ""
	}
	prod := c.firestoreProject == prodFirestoreProject
	if (prod && c.firestoreEmulator == "" && c.firestoreDatabase != prodFirestoreDatabase) ||
		(!prod && c.firestoreDatabase != "") {
		return liveConfig{}, errors.New("FIRESTORE_DATABASE_ID names an unsupported database for FIRESTORE_PROJECT")
	}
	return c, nil
}

// ownerSource reads the owner's private-cloud switches behind the account deletion fence.
type ownerSource interface {
	Owner(ctx context.Context, uid string) (pushdowner.Owner, error)
}

// developer is what Python keeps in Redis for one owner: the audio-bytes developer webhook
// interval (users:{uid}:developer:webhook*), nil when off, and whether an enabled app
// consumes audio bytes (users:{uid}:enabled_plugins, then the apps count query).
type developer struct {
	webhookSeconds *int
	audioApps      bool
}

// developerSource reads the developer switches once per socket.
type developerSource interface {
	Developer(ctx context.Context, uid string) (developer, error)
}

// custodian commits one private-cloud window and returns its opcode-203 receipt.
type custodian interface {
	Commit(ctx context.Context, uid string, encrypted bool, w pushd.Window) (pushd.Receipt, error)
}

// liveAdapters are the real adapters behind each port. A nil field has no adapter in this
// build, and live mode refuses to start while any is nil.
type liveAdapters struct {
	owner       ownerSource
	developer   developerSource
	custody     custodian
	transcripts map[string]transcriptSink
	audio       map[pushd.AudioKind]audioSink
	finalizer   finalizer
	speaker     speakerLearner
}

// openLive connects the adapters this build has. Opening makes no RPC; the first socket's
// settings read is the first call.
func openLive(ctx context.Context, cfg liveConfig) (liveAdapters, func() error, error) {
	docs, err := docstore.Open(ctx, docstore.Config{
		Project: cfg.firestoreProject, Database: cfg.firestoreDatabase, Emulator: cfg.firestoreEmulator,
	})
	if err != nil {
		return liveAdapters{}, nil, fmt.Errorf("pushd firestore: %w", err)
	}
	storage, err := gcs.NewService(ctx, option.WithScopes(gcs.DevstorageReadWriteScope))
	if err != nil {
		return liveAdapters{}, nil, errors.Join(fmt.Errorf("pushd storage: %w", err), docs.Close())
	}
	owner := pushdowner.Store{Docs: docs, Clock: clock.System{}}
	return liveAdapters{
		owner: owner,
		custody: pushdcustody.Writer{
			Objects: storage.Objects, Bucket: cfg.privateBucket, Codec: crypt.New(cfg.encryptionSecret), Fence: owner,
		},
	}, docs.Close, nil
}

// sinksFor is the one place a mode picks its ports. Shadow never touches a live adapter, so
// a shadow pod cannot deliver a webhook or write custody whatever it was given.
func sinksFor(mode string, shadowSettings pushd.Settings, live liveAdapters) (sinks, []string) {
	if mode != modeLive {
		return shadowSinks(shadowSettings), nil
	}
	return liveSinks(live)
}

// liveSinks wires the live adapters into ports and names every port still without one.
func liveSinks(a liveAdapters) (sinks, []string) {
	var missing []string
	need := func(present bool, name string) {
		if !present {
			missing = append(missing, name)
		}
	}
	need(a.owner != nil, "owner_settings")
	need(a.developer != nil, "developer_settings")
	need(a.custody != nil, "private_cloud_custody")
	for _, name := range []string{sinkIntegrations, sinkTranscriptWebhook} {
		need(a.transcripts[name] != nil, name)
	}
	for _, kind := range []pushd.AudioKind{pushd.AudioApp, pushd.AudioWebhook} {
		need(a.audio[kind] != nil, audioSinkName(kind))
	}
	need(a.finalizer != nil, sinkFinalization)
	need(a.speaker != nil, sinkSpeakerLearning)
	slices.Sort(missing)
	return sinks{
		settings:    liveSettings{owner: a.owner, developer: a.developer},
		transcripts: a.transcripts,
		audio:       a.audio,
		finalizer:   a.finalizer,
		speaker:     a.speaker,
		custody:     a.custody,
	}, missing
}

// liveSettings is the once-per-socket settings read: the Firestore owner settings behind the
// deletion fence, then the developer switches.
type liveSettings struct {
	owner     ownerSource
	developer developerSource
}

func (l liveSettings) Settings(ctx context.Context, uid string) (pushd.Settings, error) {
	owner, err := l.owner.Owner(ctx, uid)
	if err != nil {
		return pushd.Settings{}, err
	}
	dev, err := l.developer.Developer(ctx, uid)
	if err != nil {
		return pushd.Settings{}, err
	}
	return pushd.Settings{
		WebhookSeconds: dev.webhookSeconds, AudioApps: dev.audioApps,
		PrivateCloudSync: owner.PrivateCloudSync, Encrypted: owner.Encrypted,
	}, nil
}

// buildSinks returns the mode's ports and a release function. Live mode refuses to start,
// like Python's _validate_static_capabilities, while any port lacks its adapter.
func buildSinks(ctx context.Context, cfg config) (sinks, func() error, error) {
	if cfg.mode != modeLive {
		s, _ := sinksFor(cfg.mode, cfg.shadowSettings, liveAdapters{})
		return s, func() error { return nil }, nil
	}
	adapters, release, err := openLive(ctx, cfg.live)
	if err != nil {
		return sinks{}, nil, err
	}
	s, missing := sinksFor(cfg.mode, cfg.shadowSettings, adapters)
	if len(missing) > 0 {
		return sinks{}, nil, errors.Join(
			fmt.Errorf("PUSHD_MODE=live needs an adapter for every port; this build has none for: %s",
				strings.Join(missing, ", ")),
			release())
	}
	return s, release, nil
}
