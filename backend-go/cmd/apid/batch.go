package main

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"golang.org/x/oauth2"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const registrySeriesBudget = 10_000

// batch owns the shared clients for one server lifetime, including partial boot.
type batch struct {
	jobs      *queue.Store
	audioPool *pgxpool.Pool
	mode      SelectionMode
	secret    string
	// cursorKey and cursorTTL sign the canonical graph's cursors as Python does.
	cursorKey string
	cursorTTL time.Duration
	// conversationList and conversationReads are the conversation list's config and counters.
	conversationList  conversationviews.ListConfig
	conversationReads *conversationviews.ReadMetrics
	unsubscribe       []byte
	docs, flagDocs    *docstore.Store
	primary           docstore.Config            // the plane docs reads, for the marker cache's key
	markers           *deletionmarkercache.Cache // the shell gate's reads of docs' deletion marker
	redis             *redisx.Client
	redisRequired     bool
	metrics           *prometheus.Registry
	flags             *edgestore.Flags
	github            *githubreleases.Client
	githubConfig      githubreleases.Config
	jwks              http.RoundTripper // Firebase key transport (see localAuth)
	namespace         string
	boost             float64 // RATE_LIMIT_BOOST of the incumbent (--rate-limit-boost); zero is 1.0
	drain             <-chan struct{}
	loops             []func(context.Context)
	probes            map[string]func(context.Context) error // readiness of mounted units
	loginTokens       oauth2.TokenSource                     // IAM database login; nil until opened (tests preset it)
	iamLogin          bool
}

func (b *batch) close() error {
	if b.audioPool != nil {
		b.audioPool.Close()
	}
	if b.jobs != nil {
		b.jobs.Close()
	}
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
	// Background loops of the mounted units stop before the clients close.
	var loops sync.WaitGroup
	defer loops.Wait()
	loopCtx, stop := context.WithCancel(ctx)
	defer stop()
	for _, run := range b.loops {
		loops.Go(func() { run(loopCtx) })
	}
	return server.ServeWithReady(ctx, ready)
}

func (b *batch) server(ctx context.Context, opt options, reg registry) (*apix.Server, error) {
	var err error
	b.boost = opt.boost
	if b.jwks, _, err = localAuth(os.Getenv("FIRESTORE_PROJECT"), os.Getenv("FIRESTORE_EMULATOR_HOST"), &b.githubConfig); err != nil {
		return nil, err
	}
	selected, err := reg.resolveRoutes(opt.mode, opt.names, opt.writes)
	if err != nil {
		return nil, err
	}
	shutdown, err := shutdownTimeout()
	if err != nil {
		return nil, err
	}
	// Shutdown starts when ctx ends: an open receipt wait then answers at once.
	b.drain = ctx.Done()
	startup, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	auth := make(apix.Authenticators)
	if err = b.openSelected(startup, opt, selected, auth); err != nil {
		return nil, err
	}
	b.metrics = prometheus.NewRegistry()
	// Only listed routes are counted; every other request passes through unscoped.
	meter, err := writeacct.New(b.metrics, writeEffects(opt.writes))
	if err != nil {
		return nil, err
	}
	if b.docs != nil {
		// APID_DELETION_MARKER_CACHE=off is the rollback: one Firestore read per gated request.
		markerRedis := b.redis
		if os.Getenv("APID_DELETION_MARKER_CACHE") == "off" {
			markerRedis = nil
		}
		// The same TTL pin as Python's: an apid entry never outlives Python's own.
		ttl := deletionmarkercache.TTLSeconds(os.LookupEnv("FSR_DELETION_NEGATIVE_TTL_SECONDS"))
		if b.markers, err = deletionmarkercache.New(b.docs, markerRedis, b.primary.Project, b.primary.Database, ttl, clock.System{}, b.metrics); err != nil {
			return nil, err
		}
	}
	salt := make([]byte, 32)
	if _, err = rand.Read(salt); err != nil {
		return nil, err
	}
	server, err := apix.New(apix.Config{ActivityHook: b.activityHook(opt.mode), RequestScope: meter.Scope, Addr: opt.addr, OpsAddr: opt.ops, Timeouts: apix.DefaultTimeouts(), MaxSeries: registrySeriesBudget,
		LogSalt: salt, ShutdownTimeout: shutdown}, auth, b, b, b.metrics, clock.System{}, slog.Default())
	if err != nil {
		return nil, err
	}
	if err = b.readiness(server); err != nil {
		return nil, err
	}
	if err = reg.mount(b, server, opt.mode, opt.names, opt.writes); err != nil {
		return nil, err
	}
	for name, ask := range b.probes {
		if err = server.AddReadiness(name, ask); err != nil {
			return nil, err
		}
	}
	return server, nil
}

// activityHook is the admission hook for AuthWithActivityHooks routes. Route-scoped
// serving records Python's platform and device activity with the same writer and Redis
// throttle keys the telemetry routes use. Without Redis the throttle would admit every
// request, so there is no hook and such a route does not mount. The local full-mode
// proof only counts admissions, persisting no user hints.
func (b *batch) activityHook(mode SelectionMode) apix.ActivityHook {
	switch {
	case mode == ModeRoutes && b.docs != nil && b.redis != nil:
		activity := usernotificationstore.NewActivity(usernotificationstore.New(b.docs), b.redis, clock.System{}, slog.Default())
		return func(ctx context.Context, a apix.Activity) {
			if client, ok := telemetrystore.ClientActivity(a.AppPlatform, a.DeviceIDHash, a.AppVersion); ok {
				activity.Record(ctx, admitted{ctx.Err, a.Tenant}, client)
			}
		}
	case mode == ModeFull && os.Getenv("FIRESTORE_EMULATOR_HOST") != "":
		counter := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_emulator_activity_total", Help: "Activity admissions in the local full-mode proof."})
		b.metrics.MustRegister(counter)
		return func(context.Context, apix.Activity) { counter.Inc() }
	}
	return nil
}

// writeEffects lists what each listed route writes, primary effect first. Every route
// records activity, which may create users/{uid} and so rotate its batch privacy token.
func writeEffects(routes map[RouteKey]bool) map[string][]writeacct.Effect {
	own := map[string][]writeacct.Effect{
		"POST /v1/users/desktop-usage/daily": {writeacct.UsageRow, writeacct.TZSeed, writeacct.TZHint},
		"PATCH /v1/users/geolocation":        {writeacct.Geolocation},
		"PATCH /v1/users/onboarding":         {writeacct.Onboarding},
	}
	effects := make(map[string][]writeacct.Effect, len(routes))
	for key := range routes {
		route := key.Method + " " + key.Pattern
		effects[route] = append(slices.Clone(own[route]),
			writeacct.ActivityUser, writeacct.ActivityDevice, writeacct.PrivacyToken, writeacct.PrivacyWindow)
	}
	return effects
}

// admitted is an admitted request's liveness for the activity hook, which runs before
// the handler and so has no apix.Call. err is the request context's Err.
type admitted struct {
	err    func() error
	tenant string
}

func (a admitted) Err() error     { return a.err() }
func (a admitted) Tenant() string { return a.tenant }

func (b *batch) configure(opts options) error {
	for _, name := range opts.names {
		switch name {
		case "review", "chat-sessions", "conversations", "folders", "phone-calls", "screen-frames":
			b.secret = os.Getenv("ENCRYPTION_SECRET")
			if err := crypt.Check(b.secret); err != nil {
				return err
			}
			if name == "conversations" {
				b.conversationList = conversationListConfig(b.secret)
			}
		case "insights":
			b.cursorKey, b.cursorTTL = canonicalCursor(os.Getenv)
		case "telemetry":
			if opts.mode == ModeFull {
				b.unsubscribe = []byte(os.Getenv("LIFECYCLE_EMAIL_SIGNING_SECRET"))
			}
		}
	}
	return nil
}

func usesRateLimiter(d UnitDescriptor) bool {
	return slices.ContainsFunc(d.Declaration.Routes, func(r apix.Route) bool { return r.Policy.RateLimit.Subject != apix.SubjectNone })
}

func (b *batch) openSelected(startup context.Context, opt options, selected registry, auth apix.Authenticators) error {
	var err error
	b.mode = opt.mode
	needsDocs := slices.ContainsFunc(selected, func(d UnitDescriptor) bool { return d.needsDocs })
	if err = b.configure(opt); err != nil {
		return err
	}
	if needsDocs && opt.mode == ModeFull && slices.ContainsFunc(selected, func(d UnitDescriptor) bool { return d.Mode == ModeFull }) && os.Getenv("FIRESTORE_EMULATOR_HOST") == "" {
		return errors.New("full write units require the loopback Firestore emulator")
	}
	b.redisRequired = slices.ContainsFunc(selected, func(d UnitDescriptor) bool { return d.needsRedis })
	host, port := os.Getenv("REDIS_DB_HOST"), os.Getenv("REDIS_DB_PORT")
	// The conversation list's Home negotiation reads Python's client markers when Redis is set.
	optional := slices.ContainsFunc(selected, usesRateLimiter) || slices.ContainsFunc(selected, func(d UnitDescriptor) bool { return d.Declaration.Name == "conversations" })
	if b.redisRequired || (host != "" && port != "" && optional) {
		if host == "" || port == "" {
			return errors.New("REDIS_DB_HOST and REDIS_DB_PORT required")
		}
		b.redis, err = redisx.New(redisx.Config{Addr: net.JoinHostPort(host, port), Password: os.Getenv("REDIS_DB_PASSWORD")})
		if err != nil {
			return err
		}
	}
	if needsDocs {
		if err = b.openDocs(startup, auth, opt.names); err != nil {
			return err
		}
	}
	// A unit selected with full wiring (--mode=all, or owning a listed route) gets its queue.
	// receipts/wait and the status poll read Go Batch session status from the same tables as
	// userstail, in any mode.
	fullUnit := func(name string) bool {
		return slices.ContainsFunc(selected, func(d UnitDescriptor) bool { return d.Declaration.Name == name && d.Mode == ModeFull })
	}
	audio := fullUnit("userstail") || slices.Contains(opt.names, synchttp.ReceiptsWaitName) ||
		slices.Contains(opt.names, synchttp.StatusPollName)
	if audio || fullUnit("action-items") {
		return b.openQueue(startup, audio)
	}
	return nil
}

func (b *batch) openQueue(startup context.Context, audio bool) error {
	url, login, err := b.databaseLogin(startup)
	if err != nil {
		return err
	}
	cfg := queue.Config{Lease: time.Minute, Workers: 1, MaxAttempts: 3, DeterministicMax: 2, ReconcileMax: 3,
		GateTimeout: time.Hour, GateAbandoned: "action_item_abandoned", Backoff: time.Second, BudgetDelay: time.Hour,
		BeforeConnect: login}
	b.jobs, err = queue.Open(startup, url, cfg, []queue.Kind{actionitemstore.EffectsDeclaration()}, nil, clock.System{})
	if err != nil {
		return fmt.Errorf("cannot open API queue: %w", err)
	}
	if !audio {
		return nil
	}
	pool, err := pgxpool.ParseConfig(url)
	if err != nil {
		return errors.New("APID_DATABASE_URL does not parse")
	}
	pool.BeforeConnect = login
	b.audioPool, err = pgxpool.NewWithConfig(startup, pool)
	if err != nil {
		return err
	}
	return sessionstore.New(b.audioPool, b.jobs).Ready(startup)
}

func (b *batch) readiness(server *apix.Server) error {
	if b.jobs != nil {
		if err := server.AddReadiness("postgres", b.jobs.Ping); err != nil {
			return err
		}
	}
	// Pooled connections outlive their login token; a new one needs a token now.
	if b.iamLogin {
		if err := server.AddReadiness("postgres-login", b.loginReady); err != nil {
			return err
		}
	}
	if b.redisRequired {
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
	primary, err := primaryFirestoreConfig(project, emulator)
	if err != nil {
		return err
	}
	docs, err := docstore.Open(ctx, primary)
	if err != nil {
		return errors.New("cannot open Firestore")
	}
	docs.OnPrivacyCommits(privacyCommits(b.redis, project, primary.Database))
	b.docs, b.primary = docs, primary
	receipts := slices.Contains(names, synchttp.ReceiptsWaitName)
	if slices.Contains(names, "edge") || slices.Contains(names, "updates") || receipts {
		cfg := edgestore.FlagsConfig{Redis: b.redis, VersionKey: edgestore.FlagsVersionKey}
		fp := os.Getenv("OMI_FLAGS_FIRESTORE_PROJECT")
		// receipt_long_poll is decided per account by the flag store; without one every account
		// would silently read off.
		if receipts && fp == "" {
			return errors.New("OMI_FLAGS_FIRESTORE_PROJECT required for synchttp-receipts-wait")
		}
		if fp != "" {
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
	return b.configureAuth(auth, project)
}

// privacyCommits invalidates Python's batch privacy decision cache after every commit that
// rotates an owner's token, as Python's writers do, on the same Redis. None without Redis.
func privacyCommits(redis *redisx.Client, project, database string) docstore.PrivacyCommits {
	if redis == nil {
		return nil
	}
	return privacywindow.New(redis, clock.System{}, project, database).Invalidate
}

func (b *batch) configureAuth(auth apix.Authenticators, project string) error {
	client := &http.Client{Timeout: 3 * time.Second, Transport: b.jwks}
	verifier, err := firebaseauth.New(firebaseauth.Config{ProjectID: project, Clock: clock.System{}, HTTPClient: client})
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
	auth[apix.AuthAdminKey], auth[apix.AuthAdminKeyUID] = registryAdmin{admin}, admin
	return nil
}

// The desktop release endpoint declares secret-key as a required FastAPI header.
type registryAdmin struct{ apix.Authenticator }

func (a registryAdmin) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if in.Path("release_id") != "" && len(in.HeaderValues("Secret-Key")) == 0 {
		return apix.Principal{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"header", "secret-key"}, Msg: "Field required"})
	}
	return a.Authenticator.Authenticate(ctx, class, in)
}

type denyAdmin struct{}

func (denyAdmin) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Unauthorized"}
}

type firebaseVerifier struct{ v *firebaseauth.Verifier }

func (f firebaseVerifier) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	authorization := in.Header("Authorization")
	if authorization == "" {
		return apix.Principal{}, &apix.Error{Status: http.StatusUnauthorized, Reason: apix.ReasonUnauthenticated, Detail: "Authorization header not found"}
	}
	scheme, token, ok := strings.Cut(authorization, " ")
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
	if b.markers == nil {
		return apix.Marker{}, errors.New("deletion gate unavailable")
	}
	fields, err := b.markers.ReadDeletionMarker(ctx, tenant)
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
	return apix.Count{Current: v.Items[0].Int, TTLSeconds: v.Items[1].Int, Max: b.effectiveMax(limit)}, nil
}

// canonicalCursor reads Python's cursor settings (backend/utils/memory/canonical_graph.py):
// the shared MEMORY_V3_CURSOR_SECRET, so a cursor either side issued pages on the other, and
// MEMORY_V3_CURSOR_TTL_SECONDS, unset or invalid meaning 600 and at least 1. With no secret
// the canonical graph answers 503 canonical_graph_unavailable, as Python's
// missing_cursor_secret does.
func canonicalCursor(getenv func(string) string) (string, time.Duration) {
	ttl := 600
	if raw := strings.TrimSpace(getenv("MEMORY_V3_CURSOR_TTL_SECONDS")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil {
			ttl = max(1, n)
		}
	}
	return getenv("MEMORY_V3_CURSOR_SECRET"), time.Duration(ttl) * time.Second
}
