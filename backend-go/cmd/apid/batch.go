package main

import (
	"context"
	"crypto/rand"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const registrySeriesBudget = 10_000

// batch owns the shared clients for one server lifetime, including partial boot.
type batch struct {
	docs, flagDocs *docstore.Store
	redis          *redisx.Client
	metrics        *prometheus.Registry
	flags          *edgestore.Flags
	github         *githubreleases.Client
	githubConfig   githubreleases.Config
	namespace      string
}

func (b *batch) close() error {
	if b.github != nil {
		b.github.Close()
	}
	var err error
	if b.flagDocs != nil {
		err = b.flagDocs.Close()
	}
	if b.docs != nil {
		err = errors.Join(err, b.docs.Close())
	}
	if b.redis != nil {
		err = errors.Join(err, b.redis.Close())
	}
	return err
}

func (b *batch) serve(ctx context.Context, opt options, reg registry, ready func(api, ops net.Addr) error) (err error) {
	defer func() { err = errors.Join(err, b.close()) }()
	server, err := b.server(ctx, opt, reg)
	if err != nil {
		return err
	}
	return server.ServeWithReady(ctx, ready)
}

func (b *batch) server(ctx context.Context, opt options, reg registry) (*apix.Server, error) {
	if _, err := reg.resolve(opt.mode, opt.names); err != nil {
		return nil, err
	}
	startup, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	auth := make(apix.Authenticators)
	var err error
	needsDocs := slices.Contains(opt.names, "edge") || slices.Contains(opt.names, "updates") || slices.Contains(opt.names, "appscatalog")
	if needsDocs || slices.Contains(opt.names, "desktop") {
		host, port := os.Getenv("REDIS_DB_HOST"), os.Getenv("REDIS_DB_PORT")
		if host == "" || port == "" {
			return nil, errors.New("REDIS_DB_HOST and REDIS_DB_PORT required")
		}
		b.redis, err = redisx.New(redisx.Config{Addr: net.JoinHostPort(host, port), Password: os.Getenv("REDIS_DB_PASSWORD")})
		if err != nil {
			return nil, err
		}
	}
	if needsDocs {
		if err = b.openDocs(startup, auth, opt.names); err != nil {
			return nil, err
		}
	}
	b.metrics = prometheus.NewRegistry()
	salt := make([]byte, 32)
	if _, err = rand.Read(salt); err != nil {
		return nil, err
	}
	server, err := apix.New(apix.Config{Addr: opt.addr, OpsAddr: opt.ops, Timeouts: apix.DefaultTimeouts(), MaxSeries: registrySeriesBudget,
		LogSalt: salt, ShutdownTimeout: 10 * time.Second}, auth, b, b, b.metrics, clock.System{}, slog.Default())
	if err != nil {
		return nil, err
	}
	if err = b.readiness(server); err != nil {
		return nil, err
	}
	if err = reg.mount(b, server, opt.mode, opt.names); err != nil {
		return nil, err
	}
	return server, nil
}

func (b *batch) readiness(server *apix.Server) error {
	if b.redis != nil {
		if err := server.AddReadiness("redis", func(ctx context.Context) error {
			v, e := b.redis.Do(ctx, "PING")
			if e != nil || v.Str != "PONG" {
				return errors.New("redis unavailable")
			}
			return nil
		}); err != nil {
			return err
		}
	}
	if b.docs != nil {
		if err := server.AddReadiness("firestore", func(ctx context.Context) error {
			_, e := b.docs.ReadDeletionMarker(ctx, "apid-readiness-probe")
			return e
		}); err != nil {
			return err
		}
	}
	return nil
}

func (b *batch) openDocs(ctx context.Context, auth apix.Authenticators, names []string) error {
	project, emulator := os.Getenv("FIRESTORE_PROJECT"), os.Getenv("FIRESTORE_EMULATOR_HOST")
	if project == "" || emulator != "" && (!demoProject.MatchString(project) || !loopback(emulator, false)) {
		return errors.New("require FIRESTORE_PROJECT and a loopback demo project for emulation")
	}
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: emulator})
	if err != nil {
		return errors.New("cannot open Firestore")
	}
	b.docs = docs
	if slices.Contains(names, "edge") || slices.Contains(names, "updates") {
		cfg := edgestore.FlagsConfig{Redis: b.redis, VersionKey: edgestore.FlagsVersionKey}
		if fp := os.Getenv("OMI_FLAGS_FIRESTORE_PROJECT"); fp != "" {
			if emulator != "" && !demoProject.MatchString(fp) {
				return errors.New("require demo flag project for emulation")
			}
			b.flagDocs, err = docstore.Open(ctx, docstore.Config{Project: fp, Database: os.Getenv("OMI_FLAGS_FIRESTORE_DATABASE"), Emulator: emulator})
			if err != nil {
				return errors.New("cannot open flag store")
			}
			cfg.Docs = b.flagDocs
		}
		b.flags = edgestore.NewFlags(cfg, clock.System{}, slog.Default())
	}
	verifier, err := firebaseauth.New(firebaseauth.Config{ProjectID: project, Clock: clock.System{}, HTTPClient: &http.Client{Timeout: 3 * time.Second}})
	if err != nil {
		return err
	}
	auth[apix.AuthFirebaseUser] = firebaseVerifier{verifier}
	var admin apix.Authenticator = denyAdmin{}
	if key := os.Getenv("ADMIN_KEY"); key != "" {
		admin, err = apix.NewAdminKey(key, os.Getenv("ADMIN_KEY_AUTH_ENABLED") == "true")
		if err != nil {
			return err
		}
	}
	auth[apix.AuthAdminKey], auth[apix.AuthAdminKeyUID] = admin, admin
	return nil
}

type denyAdmin struct{}

func (denyAdmin) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Unauthorized"}
}

type firebaseVerifier struct{ v *firebaseauth.Verifier }

func (f firebaseVerifier) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	scheme, token, ok := strings.Cut(in.Header("Authorization"), " ")
	if len(in.HeaderValues("Authorization")) == 1 && ok && strings.EqualFold(scheme, "Bearer") && token != "" {
		uid, err := f.v.Verify(ctx, token)
		if err == nil {
			return apix.Principal{Tenant: uid}, nil
		}
		if errors.Is(err, firebaseauth.ErrKeysUnavailable) {
			return apix.Principal{}, &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "Authorization temporarily unavailable"}
		}
	}
	return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Invalid authorization token"}
}

func (b *batch) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	if b.docs == nil {
		return apix.Marker{}, errors.New("deletion gate unavailable")
	}
	fields, err := b.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

func (b *batch) Take(ctx context.Context, limit apix.RateLimit, key string) (apix.Count, error) {
	if b.redis == nil {
		return apix.Count{}, errors.New("rate limiter unavailable")
	}
	const script = `local n = redis.call('INCR', KEYS[1])
 local ttl = redis.call('TTL', KEYS[1])
 if n == 1 or ttl < 0 then
   redis.call('EXPIRE', KEYS[1], ARGV[1])
   ttl = tonumber(ARGV[1])
 end
 return {n, ttl}`
	v, err := b.redis.Do(ctx, "EVAL", script, "1", "rl:"+limit.Name+":"+key, strconv.FormatInt(int64(limit.Window/time.Second), 10))
	if err != nil || len(v.Items) != 2 {
		return apix.Count{}, errors.New("rate counter unavailable")
	}
	return apix.Count{Current: v.Items[0].Int, TTLSeconds: v.Items[1].Int, Max: int64(limit.Max)}, nil
}
