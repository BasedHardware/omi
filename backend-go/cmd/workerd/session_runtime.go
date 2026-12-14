package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"

	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/idtoken"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type sessionRuntime struct {
	handler http.Handler
	store   *sessionstore.Store
	privacy sessionprivacy.Store
	steps   *prometheus.CounterVec
	purger  sessionPurger
	writer  batchconv.SessionWriter
	records *recordPublisher
	// nativeRecord runs the promotion pass; record kinds are admitted only when on.
	nativeRecord bool
	outbox       batchfollow.SessionOutbox
	gpu          sessionGPU
	vendors      map[session.Route]sessionVendor
	soniox       *speech.ReservedSoniox
	close        func()
}

func migrateSession(ctx context.Context, databaseURL string) error {
	pool, err := pgxpool.New(ctx, databaseURL)
	if err != nil {
		return err
	}
	defer pool.Close()
	if err := sessionstore.New(pool, nil).Migrate(ctx); err != nil {
		return err
	}
	return sessionprivacy.New(pool).Migrate(ctx)
}

func openSessionRuntime(ctx, startup context.Context, cfg config, q *queue.Store, registry *prometheus.Registry, logger *slog.Logger) (*sessionRuntime, error) {
	s := cfg.session
	store, privacy, docs, closeRuntime, err := openSessionStores(ctx, startup, cfg, q, logger)
	if err != nil {
		return nil, err
	}
	storage, err := gcs.NewService(ctx)
	if err != nil {
		closeRuntime()
		return nil, errors.New("could not open session object adapter")
	}
	validator, err := idtoken.NewValidator(ctx)
	if err != nil {
		closeRuntime()
		return nil, errors.New("could not open session compute authentication")
	}
	codec := crypt.New(cfg.encryptionSecret)
	objects := batchobjects.SessionObjects{Objects: storage.Objects, Bucket: s.bucket, Namespace: s.namespace, Codec: codec}
	store.Plans = &sessionstore.PlanReader{Docs: docs, Clock: clock.System{}}
	ops, intakes, steps := registerSessionMetrics(registry, store)
	gpu := sessionGPU{logger: logger, queue: q, store: store, objects: objects, lease: cfg.policy.Lease, maxAttempts: cfg.policy.MaxAttempts}
	writer := batchconv.SessionWriter{Docs: docs, Codec: codec, Clock: clock.System{},
		Count: func(path, op string, n int) { ops.WithLabelValues(path, op).Add(float64(n)) },
	}
	vendors := make(map[session.Route]sessionVendor)
	vendors[session.Modulate] = speech.NewReservedModulate(s.modulateKey)
	soniox := speech.NewReservedSoniox(s.sonioxKey, clock.System{}, logger, store)
	vendors[session.Soniox] = soniox
	edge := sessionHTTP{queue: q, store: store, clock: clock.System{}, secret: []byte(s.edgeKey), vendor: vendors, byok: s.byok, admitUpload: privacy.Admit,
		nativeRecord:  s.nativeRecord,
		intake:        session.Intake{Queue: q, Store: store, Objects: objects},
		observeIntake: func(outcome string) { intakes.WithLabelValues(outcome).Inc() }}
	compute := batchComputeEndpoint{compute: gpu,
		caller: authorizeBatchCompute(validator.Validate, s.audience, s.subject)}
	mux := http.NewServeMux()
	mux.Handle("POST "+sessionAdmissionPath, edge.authFunded(edge.admit))
	mux.Handle("POST /internal/batch/session-seal", edge.auth(edge.seal))
	mux.Handle("GET "+sessionStatusPath+"{handle}", edge.auth(edge.status))
	mux.Handle("GET /internal/batch/session-ready", edge.auth(func(w http.ResponseWriter, _ *http.Request, _ string) {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "ready": true})
	}))
	mux.Handle(batchComputePath, compute.routes())
	registerSessionPrivacy(mux, batchComputeEndpoint{
		caller: authorizeBatchCompute(validator.Validate, s.audience, s.privacySubject),
	}, privacy)
	purger := sessionPurger{store: privacy, queue: q, docs: docs,
		objects: objects,
		age: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "omi_session_privacy_oldest_pending_purge_age_seconds",
			Help: "Age of the oldest pending Go session privacy purge, zero when none is pending.",
		}),
	}
	registry.MustRegister(purger.age)
	outbox, err := openSessionOutbox(ctx, s.summary, writer)
	if err != nil {
		closeRuntime()
		return nil, err
	}
	records := &recordPublisher{writer: batchconv.RecordWriter{SessionWriter: writer}, logger: logger}
	return &sessionRuntime{handler: mux, store: store, steps: steps, privacy: privacy, purger: purger, writer: writer, records: records,
		nativeRecord: s.nativeRecord, gpu: gpu, vendors: vendors, soniox: soniox, outbox: outbox, close: closeRuntime}, nil
}

func registerSessionMetrics(registry *prometheus.Registry, store *sessionstore.Store) (operations, intakes, steps *prometheus.CounterVec) {
	operations = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_session_firestore_operations_total",
		Help: "Firestore document operation attempts made by the Go session log."}, []string{"path", "operation"})
	intakes = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_intake_total",
		Help: "Go Batch workerd admission RPCs with a success or service error."}, []string{"outcome"})
	units := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_completed_units_total",
		Help: "Go Batch units newly settled successfully or admitted as silent."}, []string{"outcome"})
	for _, outcome := range []string{"ok", "error"} {
		intakes.WithLabelValues(outcome)
	}
	for _, outcome := range []string{"complete", "silent"} {
		units.WithLabelValues(outcome)
	}
	store.ObserveCompleted = func(outcome string, count int) { units.WithLabelValues(outcome).Add(float64(count)) }
	steps = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_session_steps_total",
		Help: "Go Batch session publication and summary dispatch attempts by result."}, []string{"phase", "outcome"})
	for _, phase := range []string{"publish", "summarize", "promote"} {
		for _, outcome := range []string{"ok", "error"} {
			steps.WithLabelValues(phase, outcome)
		}
	}
	steps.WithLabelValues("publish", "handoff")
	registry.MustRegister(operations, intakes, units, steps, newCustodyCollector(store, clock.System{}))
	return operations, intakes, steps
}

func openSessionStores(ctx, startup context.Context, cfg config, q *queue.Store, logger *slog.Logger) (*sessionstore.Store, sessionprivacy.Store, *docstore.Store, func(), error) {
	pool, err := pgxpool.New(startup, cfg.databaseURL)
	if err != nil {
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("could not open session Postgres pool")
	}
	store := sessionstore.New(pool, q)
	// Admission holds a per-owner privacy transaction while intake uses the
	// session pool, so the two cannot exhaust each other's connections.
	privacyPool, err := pgxpool.New(startup, cfg.databaseURL)
	if err != nil {
		pool.Close()
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("could not open session privacy Postgres pool")
	}
	docs, err := docstore.Open(ctx, docstore.Config{Project: cfg.firestoreProject, Database: cfg.firestoreDatabase})
	if err != nil {
		pool.Close()
		privacyPool.Close()
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("could not open session document adapter")
	}
	closeRuntime := func() {
		pool.Close()
		privacyPool.Close()
		if closeErr := docs.Close(); closeErr != nil {
			logger.Warn("could not close session document adapter")
		}
	}
	if readyErr := store.Ready(startup); readyErr != nil {
		closeRuntime()
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("session log schema is unavailable")
	}
	privacy := sessionprivacy.New(privacyPool)
	if readyErr := privacy.Ready(startup); readyErr != nil {
		closeRuntime()
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("session privacy schema is unavailable")
	}
	return store, privacy, docs, closeRuntime, nil
}

func openSessionOutbox(ctx context.Context, dispatch batchfollow.Dispatch, writer batchconv.SessionWriter) (batchfollow.SessionOutbox, error) {
	outbox := batchfollow.SessionOutbox{Docs: writer.Docs, Count: writer.Count}
	if dispatch.Queue != "" {
		client, err := cloudtasks.NewService(ctx)
		if err != nil {
			return outbox, errors.New("could not open session summary task adapter")
		}
		outbox.Policy.Default = dispatch
		outbox.Tasks = &batchfollow.NamedTasks{Client: client}
	}
	return outbox, nil
}

func (s *sessionRuntime) run(ctx context.Context, logger *slog.Logger) {
	if s == nil {
		return
	}
	var group sync.WaitGroup
	for route, adapter := range s.vendors {
		group.Go(func() {
			s.tick(ctx, logger, "vendor", time.Second, func(ctx context.Context) error {
				return s.gpu.vendorPass(ctx, route, adapter)
			})
		})
	}
	group.Go(func() { s.tick(ctx, logger, "summary", 10*time.Second, s.summarize) })
	if s.nativeRecord {
		group.Go(func() { s.tick(ctx, logger, "promote", time.Second, s.promote) })
	}
	group.Go(func() { s.tick(ctx, logger, "compute_expiry", 15*time.Second, s.store.ExpireAuthorized) })
	group.Go(func() { s.tick(ctx, logger, "soniox_staging", 30*time.Second, s.soniox.SweepStaging) })
	group.Go(func() { s.tick(ctx, logger, "privacy_purge", 15*time.Second, s.purger.pass) })
	group.Go(func() {
		s.tick(ctx, logger, "privacy_refresh", time.Minute, func(ctx context.Context) error {
			pass, cancel := context.WithTimeout(ctx, 9*time.Minute)
			defer cancel()
			return s.privacy.Refresh(pass, s.writer.Docs)
		})
	})
	s.tick(ctx, logger, "publish", time.Second, s.publish)
	group.Wait()
}

func (s *sessionRuntime) tick(ctx context.Context, logger *slog.Logger, operation string, interval time.Duration, pass func(context.Context) error) {
	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			if err := pass(ctx); err != nil && ctx.Err() == nil {
				logger.Warn("session log pass failed", "operation", operation)
			}
		}
	}
}

func (s *sessionRuntime) publish(ctx context.Context) error {
	now := time.Now()
	const batchSize = 32
	s.records.sweep(now)
	// Each parked key can displace at most one row in the ordered query.
	targets, err := s.privacy.PublicationTargets(ctx, now, batchSize+len(s.records.parked))
	if err != nil {
		return err
	}
	var passErr error
	remaining := batchSize
	for _, target := range targets {
		if _, parked := s.records.parked[target]; parked {
			continue
		}
		if remaining == 0 {
			break
		}
		remaining--
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		err := s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
			return scope.Subject(work, "session.publish", target.ID, func() error {
				refused, err := s.privacy.PublicationRefused(work, target.UID, target.ID)
				if err != nil || refused {
					return err
				}
				return s.store.Publish(work, scope.Admitting(), target.ID, now, s.records.writer)
			})
		})
		cancel()
		if errors.Is(err, batchconv.ErrRecordRollover) {
			s.records.park(target, now)
			s.observeHandoff()
			continue
		}
		if !errors.Is(err, queue.ErrErased) && !errors.Is(err, session.ErrAbsent) {
			s.observeStep("publish", err)
			passErr = errors.Join(passErr, err)
		}
	}
	return passErr
}

func (s *sessionRuntime) summarize(ctx context.Context) error {
	now := time.Now()
	targets, err := s.store.SummaryTargets(ctx, now, 32)
	if err != nil {
		return err
	}
	var passErr error
	for _, target := range targets {
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		err := s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
			return s.store.Summarize(work, scope.Admitting(), target.ID, now, s.outbox)
		})
		cancel()
		if !errors.Is(err, queue.ErrErased) && !errors.Is(err, session.ErrAbsent) {
			s.observeStep("summarize", err)
			passErr = errors.Join(passErr, err)
		}
	}
	return passErr
}

func (s *sessionRuntime) observeStep(phase string, err error) {
	if s.steps != nil {
		outcome := "ok"
		if err != nil {
			outcome = "error"
		}
		s.steps.WithLabelValues(phase, outcome).Inc()
	}
}
