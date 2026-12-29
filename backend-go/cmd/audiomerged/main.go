// Command audiomerged serves only the explicitly selected Cloud Tasks audio merge route.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/idtoken"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
	"google.golang.org/api/transport"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/playbackwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/cloudtasks"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	pw "github.com/BasedHardware/omi/backend-go/internal/adapters/playbackworker"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	cfg, err := playbackwire.ReadMergeConfig(os.Getenv)
	if err == nil {
		err = serve(ctx, cfg)
	}
	cancel()
	if err != nil {
		slog.Error("audio merge worker stopped")
		os.Exit(1)
	}
}

func serve(ctx context.Context, cfg playbackwire.MergeConfig) (err error) {
	if opusdec.Version() == "" {
		return errors.New("audio merge requires libopus")
	}
	startup, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	docs, err := docstore.Open(startup, cfg.Docs)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, docs.Close()) }()
	redis, err := redisx.New(cfg.Redis)
	if err != nil {
		return err
	}
	defer func() { err = errors.Join(err, redis.Close()) }()
	storage, err := gcs.NewService(startup)
	if err != nil {
		return err
	}
	queue, err := dispatcher(ctx, cfg.Tasks)
	if err != nil {
		return err
	}
	owner := routing{cfg, docs}
	codec := crypt.New(cfg.Secret)
	reg := prometheus.NewRegistry()
	lookups, err := pw.NewLookups(reg)
	if err != nil {
		return err
	}
	sources := pw.Chunks{Docs: docs, Objects: storage.Objects, Codec: &codec, Regional: cfg.Regional, AAC: cfg.AAC(), DisableGapped: cfg.DisableGapped, ListRegional: cfg.ListRegional, Lookups: lookups,
		RawEnabled: func(string) bool { return cfg.ReadArchive() }, Buckets: owner.buckets, Opus: func(rate int) (pw.Decoder, error) { return opusdec.NewOpus(rate) }}
	damaged := audiospans.NewDamageCounter()
	reg.MustRegister(damaged)
	w, err := pw.New(startup, pw.Config{OrdinaryAudio: playbackwire.OrdinaryAudio, ObserveDamage: damaged.Inc, Docs: docs, Redis: redis, Stage: cfg.Stage, Bucket: owner.bucket, CheckWrite: writeGate(pushdowner.Store{Docs: docs, Clock: clock.System{}}), Cutover: owner.cutover,
		Objects: storage.Objects, Sources: sources, Queue: queue, Clock: clock.System{}, OnDemand: cfg.OnDemand(), MaxAttempts: cfg.MaxAttempts()})
	if err != nil {
		return err
	}
	server, err := listener(cfg, w, reg, idtoken.Validate)
	if err != nil {
		return err
	}
	cancel()
	return server.Serve(ctx)
}

func dispatcher(ctx context.Context, cfg cloudtasks.Config) (*cloudtasks.Dispatcher, error) {
	creds, err := transport.Creds(ctx, option.WithScopes("https://www.googleapis.com/auth/cloud-platform"))
	if err != nil {
		return nil, err
	}
	cfg.Endpoint = cloudhttp.Config{HTTP: &http.Client{}, BaseURL: "https://cloudtasks.googleapis.com", Timeout: 10 * time.Second}
	cfg.Token = func(ctx context.Context) (string, error) {
		if err := ctx.Err(); err != nil {
			return "", err
		}
		token, e := creds.TokenSource.Token()
		if e != nil {
			return "", e
		}
		return token.AccessToken, nil
	}
	return cloudtasks.New(cfg)
}

func listener(cfg playbackwire.MergeConfig, w synchttp.AudioMerge, reg *prometheus.Registry, validate apix.TokenValidator) (*apix.Server, error) {
	auth, err := apix.NewInternalOIDC(apix.OIDCConfig{Audience: cfg.Tasks.Audience, Invoker: cfg.Tasks.ServiceAccount}, validate)
	if err != nil {
		return nil, err
	}
	unit, err := synchttp.AudioMergeUnit(w)
	if err != nil {
		return nil, err
	}
	auths := make(apix.Authenticators)
	auths[apix.AuthInternalOIDC] = auth
	s, err := apix.New(cfg.Shell, auths, unused{}, unused{}, reg, clock.System{}, slog.Default())
	if err != nil {
		return nil, err
	}
	if err = s.Mount(unit); err != nil {
		return nil, err
	}
	return s, nil
}

func writeGate(owner pushdowner.Store) func(context.Context, string, string) error {
	return func(ctx context.Context, uid, rid string) error {
		err := owner.CheckWrite(ctx, uid, rid)
		switch {
		case errors.Is(err, pushdowner.ErrDestructiveOperation):
			return pw.ErrDestructive
		case errors.Is(err, pushdowner.ErrConversationDeleted):
			return pb.ErrDeleted
		default:
			return err
		}
	}
}

// The internal task has no end-user principal. Worker transactions fence the payload owner.
type unused struct{}

func (unused) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{}, errors.New("unexpected shell gate")
}
func (unused) Take(context.Context, apix.RateLimit, string) (apix.Count, error) {
	return apix.Count{}, errors.New("unexpected shell limit")
}
