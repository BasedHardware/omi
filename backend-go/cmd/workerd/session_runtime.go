package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"strings"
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

// sessionWiringValid is the configuration the session runtime refuses to start without.
// preflight applies the same predicate, so a deployment it passes does not then fail here.
func sessionWiringValid(key, bucket, namespace, audience, subject string) bool {
	return len(key) >= 32 && batchOpaqueID(bucket, 223) && batchOpaqueID(namespace, 64) &&
		strings.HasPrefix(namespace, "batch_pipeline_") && audience != "" && subject != ""
}

func openSessionRuntime(ctx, startup context.Context, cfg config, q *queue.Store, registry *prometheus.Registry, lookup lookupEnv, key string, logger *slog.Logger) (*sessionRuntime, error) {
	bucket, _ := lookup("GO_BATCH_SESSION_BUCKET")
	namespace, _ := lookup("GO_BATCH_SESSION_NAMESPACE")
	audience, _ := lookup("GO_BATCH_COMPUTE_AUDIENCE")
	subject, _ := lookup("GO_BATCH_COMPUTE_SUBJECT")
	privacySubject, _ := lookup("GO_BATCH_PRIVACY_SUBJECT")
	if !sessionWiringValid(key, bucket, namespace, audience, subject) {
		return nil, errors.New("invalid session log edge, staging or compute configuration")
	}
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
	objects := batchobjects.SessionObjects{Objects: storage.Objects, Bucket: bucket, Namespace: namespace, Codec: codec}
	ops, intakes, steps := registerSessionMetrics(registry, store)
	gpu := sessionGPU{logger: logger, queue: q, store: store, objects: objects, lease: cfg.policy.Lease, maxAttempts: cfg.policy.MaxAttempts}
	writer := batchconv.SessionWriter{Docs: docs, Codec: codec, Clock: clock.System{},
		Count: func(path, op string, n int) { ops.WithLabelValues(path, op).Add(float64(n)) },
	}
	byok, err := sessionBYOK(lookup)
	if err != nil {
		closeRuntime()
		return nil, err
	}
	vendors := sessionVendors(lookup, logger)
	edge := sessionHTTP{queue: q, store: store, clock: clock.System{}, secret: []byte(key), vendor: vendors, byok: byok, admitUpload: privacy.Admit,
		nativeRecord:  cfg.nativeRecord,
		intake:        session.Intake{Queue: q, Store: store, Objects: objects},
		observeIntake: func(outcome string) { intakes.WithLabelValues(outcome).Inc() }}
	compute := batchComputeEndpoint{compute: gpu, pullChunks: gpu.pull,
		caller: authorizeBatchCompute(validator.Validate, audience, subject)}
	mux := http.NewServeMux()
	mux.Handle("POST "+sessionAdmissionPath, edge.authFunded(edge.admit))
	mux.Handle("POST /internal/batch/session-seal", edge.auth(edge.seal))
	mux.Handle("GET "+sessionStatusPath+"{handle}", edge.auth(edge.status))
	mux.Handle("GET /internal/batch/session-ready", edge.auth(func(w http.ResponseWriter, _ *http.Request, _ string) {
		writeBatchCompute(w, http.StatusOK, map[string]any{"version": 1, "ready": true})
	}))
	mux.Handle(batchComputePath, compute.routes())
	registerSessionPrivacy(mux, batchComputeEndpoint{
		caller: authorizeBatchCompute(validator.Validate, audience, privacySubject),
	}, privacy)
	purger := sessionPurger{store: privacy, queue: q, docs: docs,
		objects: objects,
		age: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "omi_session_privacy_oldest_pending_purge_age_seconds",
			Help: "Age of the oldest pending Go session privacy purge, zero when none is pending.",
		}),
	}
	registry.MustRegister(purger.age)
	outbox, err := openSessionOutbox(ctx, lookup, writer)
	if err != nil {
		closeRuntime()
		return nil, err
	}
	records := &recordPublisher{writer: batchconv.RecordWriter{SessionWriter: writer}, logger: logger}
	return &sessionRuntime{handler: mux, store: store, steps: steps, privacy: privacy, purger: purger, writer: writer, records: records,
		nativeRecord: cfg.nativeRecord, gpu: gpu, vendors: vendors, outbox: outbox, close: closeRuntime}, nil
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
	registry.MustRegister(operations, intakes, units, steps)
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

// sessionBYOK reads the BYOK admission kill switch. Unset means on: Python
// decides which owners are BYOK and signs that decision into the owner proof.
func sessionBYOK(lookup lookupEnv) (bool, error) {
	switch value, _ := lookup("GO_BATCH_SESSION_BYOK"); value {
	case "", "on":
		return true, nil
	case "off":
		return false, nil
	default:
		return false, errors.New("invalid GO_BATCH_SESSION_BYOK; want on or off")
	}
}

func sessionVendors(lookup lookupEnv, logger *slog.Logger) map[session.Route]sessionVendor {
	vendors := make(map[session.Route]sessionVendor)
	if vendorKey, _ := lookup("MODULATE_API_KEY"); vendorKey != "" {
		vendors[session.Modulate] = speech.NewReservedModulate(vendorKey)
	}
	if vendorKey, _ := lookup("SONIOX_API_KEY"); vendorKey != "" {
		vendors[session.Soniox] = speech.NewReservedSoniox(vendorKey, clock.System{}, logger)
	}
	return vendors
}

func openSessionOutbox(ctx context.Context, lookup lookupEnv, writer batchconv.SessionWriter) (batchfollow.SessionOutbox, error) {
	outbox := batchfollow.SessionOutbox{Docs: writer.Docs, Count: writer.Count}
	queueName, _ := lookup("GO_BATCH_SESSION_SUMMARY_QUEUE")
	handler, _ := lookup("GO_BATCH_SESSION_SUMMARY_HANDLER")
	invoker, _ := lookup("GO_BATCH_SESSION_SUMMARY_INVOKER")
	if queueName != "" || handler != "" || invoker != "" {
		if !strings.HasPrefix(queueName, "projects/") || !strings.HasPrefix(handler, "https://") || invoker == "" {
			return outbox, errors.New("invalid session summary dispatch configuration")
		}
		client, err := cloudtasks.NewService(ctx)
		if err != nil {
			return outbox, errors.New("could not open session summary task adapter")
		}
		outbox.Policy.Default = batchfollow.Dispatch{Queue: queueName, Handler: handler, Audience: handler, InvokerSA: invoker}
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
				call, cancel := context.WithTimeout(ctx, 6*time.Minute)
				defer cancel()
				return s.gpu.vendorPass(call, route, adapter)
			})
		})
	}
	group.Go(func() { s.tick(ctx, logger, "summary", 10*time.Second, s.summarize) })
	if s.nativeRecord {
		group.Go(func() { s.tick(ctx, logger, "promote", time.Second, s.promote) })
	}
	group.Go(func() { s.tick(ctx, logger, "compute_expiry", 15*time.Second, s.store.ExpireAuthorized) })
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
	targets, err := s.privacy.PublicationTargets(ctx, now, 32)
	if err != nil {
		return err
	}
	var passErr error
	for _, target := range targets {
		if s.records.skip(target, now) {
			continue
		}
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
