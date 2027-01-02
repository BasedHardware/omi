package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"sync"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/idtoken"
	"google.golang.org/api/option"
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
	sealer  *recordingSealer
	handler http.Handler
	store   *sessionstore.Store
	privacy sessionprivacy.Store
	steps   *prometheus.CounterVec
	purger  sessionPurger
	ages    *ageCollector
	writer  batchconv.SessionWriter
	records *recordPublisher

	chunkRecovery chunkRecovery
	chunkCounter  *chunkCounter // nil when GO_SESSION_CHUNKS_RETENTION_ENABLED is false
	// nativeRecord runs the promotion pass; record kinds are admitted only when on.
	nativeRecord  bool
	nativeSummary *batchEnrichment
	// Only the single promotion ticker advances the scan. A restart rechecks from the beginning.
	outbox            batchfollow.SessionOutbox
	gpu               sessionGPU
	vendors           map[session.Route]sessionVendor
	vendorConcurrency int
	sonioxConcurrency int
	seeder            retentionSeeder
	audio             *audioTasks
	close             func()
}

func newCustodyFailures() *prometheus.CounterVec {
	custodyFailures := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_custody_failures_total",
		Help: "External Go Batch custody failures observed by workerd.",
	}, []string{"reason"})
	for _, reason := range []string{"epoch_sealed", "receipt_conflict", "seal_error", "sealed_receipts_error"} {
		custodyFailures.WithLabelValues(reason)
	}
	return custodyFailures
}

func openSessionRuntime(ctx, startup context.Context, cfg config, q *queue.Store, registry *prometheus.Registry, logger *slog.Logger) (*sessionRuntime, error) {
	s := cfg.session
	store, privacy, docs, closeRuntime, err := openSessionStores(ctx, startup, cfg, q, newSessionFirestoreAccounting(registry), logger)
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
	store.Copies = objects
	configureRecording(startup, cfg, store, objects, logger)
	store.RegisterFinalTry(registry)
	ops, intakes, invalid, steps, paidReleases := registerSessionMetrics(registry, store)
	sampler, ages, custodyFailures, err := registerSamplers(registry, store, cfg)
	if err != nil {
		closeRuntime()
		return nil, err
	}
	gpu := sessionGPU{logger: logger, queue: q, store: store, objects: objects, lease: cfg.policy.Lease, maxAttempts: cfg.policy.MaxAttempts, language: newLanguageGate(sessionstore.PreferenceReader{Docs: docs}, registry),
		cohere: openCohereLane(startup, store, registry, logger)}
	writer := batchconv.SessionWriter{RecordingReads: store.RecordingReads, Docs: docs, Codec: codec, Clock: clock.System{},
		ObserveAmbientText: newAmbientText(registry).Observe,
		ObserveCaptureText: newCaptureText(registry),
		Count:              func(path, op string, n int) { ops.WithLabelValues(path, op).Add(float64(n)) },
		PartsEnabled:       s.parts.admits,
	}
	privacy.DiscardProvisional = writer.ProvisionalCleanup(q)
	vendors := sessionVendors(s, registry, &gpu, sampler, logger, store)
	edge := sessionHTTP{recordingSeal: cfg.recordingSeal && store.RecordingFailure != nil, retryEnabled: cfg.ownerRetry && store.RetryInstalled(startup), retrySeconds: cfg.retrySeconds, retryWriter: writer, queue: q, store: store, clock: clock.System{}, secret: []byte(s.edgeKey), vendor: vendors, byok: s.byok, admitUpload: privacy.AdmitPrepared,
		ownerPending: func(ctx context.Context, uid string) (bool, error) {
			return sessionprivacy.OwnerPending(ctx, docs, uid)
		},
		nativeRecord: s.nativeRecord, cohere: gpu.cohere,
		recordSlots: make(chan struct{}, recordReadSlots), recordReadable: sessionprivacy.RecordReads(docs),
		walkRecord: s.recordReader(storage.Objects, docs, &codec),
		saverKey:   []byte(s.saverKey), pullAudio: s.pullAudio,
		intake:         session.Intake{Queue: q, Store: store, Objects: objects},
		observeInvalid: func(detail string) { invalid.WithLabelValues(detail).Inc() },
		observeIntake:  func(outcome string) { intakes.WithLabelValues(outcome).Inc() },
		observeCustody: func(reason string) { custodyFailures.WithLabelValues(reason).Inc() },
		observeRelease: func(state string) { paidReleases.WithLabelValues(state).Inc() }}
	compute := batchComputeEndpoint{compute: gpu,
		caller: authorizeBatchCompute(validator.Validate, s.audience, s.subject)}
	mux := http.NewServeMux()
	edge.mount(mux)
	mux.Handle(batchComputePath, compute.routes())
	privacyAuth := batchComputeEndpoint{
		caller: authorizeBatchCompute(validator.Validate, s.audience, s.privacySubject),
	}
	registerSessionPrivacy(mux, privacyAuth, privacy)
	registerRecordRetention(mux, privacyAuth, store)
	registerSessionCoverDue(mux, privacyAuth, store)
	purger := sessionPurger{store: privacy, queue: q, docs: docs, objects: objects, gate: eraseGate(docs), purgeMetrics: newPurgeMetrics(registry)}
	outbox, err := openSessionOutbox(ctx, s.summary, writer)
	if err != nil {
		closeRuntime()
		return nil, err
	}
	configureSummaryMeasurement(store, &outbox, registry, logger)
	writer.WakeV3 = v3Waker(outbox, steps)
	flags, closeWakes, err := openReceiptWakes(ctx, cfg, store, docs, registry, logger)
	if err != nil {
		closeRuntime()
		return nil, err
	}
	gpu.cohere.follow(flags)
	records := &recordPublisher{writer: batchconv.RecordWriter{SessionWriter: writer}, logger: logger, publicationSchedule: newPublicationSchedule(registry)}
	return &sessionRuntime{sealer: newRecordingSealer(cfg, docs), chunkRecovery: s.chunkRecovery, chunkCounter: newChunkCounter(s.chunkRetention, store, cfg.databaseURL, registry, logger), handler: mux, store: store, steps: steps, privacy: privacy, purger: purger, ages: ages, writer: writer, records: records,
		nativeRecord: s.nativeRecord, gpu: gpu, vendors: vendors, vendorConcurrency: s.vendorConcurrency, sonioxConcurrency: s.sonioxConcurrency, outbox: outbox, audio: openAudioTasks(s.saveAudio, s.pullAudio, registry, outbox, store), close: func() { closeWakes(); sampler.Close(ctx); closeRuntime() }}, nil
}

func configureSummaryMeasurement(store *sessionstore.Store, outbox *batchfollow.SessionOutbox, registry *prometheus.Registry, logger *slog.Logger) {
	store.SummaryRevision = readSummaryRevision(os.DirFS("/var/run/workerd-summary"), logger)
	outbox.MeasureSummary = store.SummaryRevision != ""
	outbox.Observe = registerBatchCandidates(registry)
}

func newAmbientText(registry *prometheus.Registry) prometheus.Histogram {
	h := prometheus.NewHistogram(prometheus.HistogramOpts{
		Name:    "omi_batch_pipeline_fresh_ambient_admitted_to_text_seconds",
		Help:    "Unit admission to first committed speech assignment for fresh ambient audio",
		Buckets: []float64{1, 2, 5, 10, 20, 30, 45, 60, 90, 120, 150, 180, 300, 600, 1800, 3600, 86400},
	})
	registry.MustRegister(h)
	return h
}

// registerSamplers exports the leader-gated fleet samples and the audio counters.
func registerSamplers(registry *prometheus.Registry, store *sessionstore.Store, cfg config) (*leader, *ageCollector, *prometheus.CounterVec, error) {
	sampler := &leader{dsn: cfg.databaseURL}
	ages := newAgeCollector(store, sampler, cfg.policy.MaxAttempts)
	failures := newCustodyFailures()
	registry.MustRegister(ages.unpublished, ages, sampler.collector(), failures)
	if err := store.RegisterAudioEvents(registry); err != nil {
		return nil, nil, nil, errors.New("could not register session audio counters")
	}
	return sampler, ages, failures, nil
}

func quietUploads(registry *prometheus.Registry) func(session.Route) {
	count := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_quiet_uploads_total",
		Help: "Upload pieces below two seconds of speech settled after two successful empty replies.",
	}, []string{"pair"})
	registry.MustRegister(count)
	modulateFirst := count.WithLabelValues("modulate_soniox")
	sonioxFirst := count.WithLabelValues("soniox_modulate")
	return func(last session.Route) {
		switch last {
		case session.Soniox:
			modulateFirst.Inc()
		case session.Modulate:
			sonioxFirst.Inc()
		case session.GPU, session.Cohere:
			return
		}
	}
}

func sessionVendors(s sessionConfig, registry *prometheus.Registry, gpu *sessionGPU, sampler *leader, logger *slog.Logger, staging speech.SonioxStaging) map[session.Route]sessionVendor {
	gpu.observeQuiet = quietUploads(registry)
	gpu.observeEmpty = emptyReplyLengths(registry)
	gpu.store.ObserveDeletion = newDeletionMetrics(registry)
	gpu.store.ObserveServerText = newServerTextMetrics(registry)
	var count429 map[session.Route]func()
	if s.routeMetrics {
		count429 = registerRoutes(registry, gpu, sampler)
	}
	vendors := make(map[session.Route]sessionVendor)
	vendors[session.Modulate] = speech.NewReservedModulate(s.modulateKey, count429[session.Modulate])
	vendors[session.Soniox] = speech.NewReservedSoniox(s.sonioxKey, clock.System{}, logger, staging, count429[session.Soniox])
	return vendors
}

func registerSessionMetrics(registry *prometheus.Registry, store *sessionstore.Store) (operations, intakes, invalid, steps, releases *prometheus.CounterVec) {
	operations = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_session_firestore_operations_total",
		Help: "Firestore document operation attempts made by the Go session log."}, []string{"path", "operation"})
	intakes = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_intake_total",
		Help: "Workerd admission outcomes including expired proofs and native record capacity or deadline refusals."}, []string{"outcome"})
	invalid = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_admission_invalid_total",
		Help: "Session admission HTTP 422 responses by validation site.",
	}, []string{"detail"})
	units := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_completed_units_total",
		Help: "Go Batch units newly settled successfully or admitted as silent."}, []string{"outcome"})
	for _, outcome := range []string{"ok", "error", "expired", "record_busy", "record_timeout", "record_inventory", "privacy_unavailable"} {
		intakes.WithLabelValues(outcome)
	}
	for _, outcome := range []string{"complete", "silent"} {
		units.WithLabelValues(outcome)
	}
	completed := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_batch_rollout_completed_units_total",
		Help: "Newly settled successful Batch compute units, including silence.",
	}, []string{"engine"})
	goCompleted := completed.WithLabelValues("go")
	store.ObserveCompleted = func(outcome string, count int) {
		units.WithLabelValues(outcome).Add(float64(count))
		goCompleted.Add(float64(count))
	}
	steps = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_session_steps_total",
		Help: "Go Batch session publication and summary dispatch attempts by result."}, []string{"phase", "outcome"})
	for _, phase := range []string{"publish", "summarize", "promote", "v3_wake"} {
		for _, outcome := range []string{"ok", "error"} {
			steps.WithLabelValues(phase, outcome)
		}
	}
	steps.WithLabelValues("publish", "handoff")
	for _, outcome := range []string{"open", "blocked", "refused", "error"} {
		steps.WithLabelValues("retention_seed", outcome)
	}
	releases = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_paid_release_total",
		Help: "Paid-plan held-chunk releases by state: processing, none, capped or unpaid."}, []string{"state"})
	for _, state := range []string{"processing", "none", "capped", "unpaid"} {
		releases.WithLabelValues(state)
	}
	registry.MustRegister(operations, intakes, invalid, units, steps, completed, releases)
	return operations, intakes, invalid, steps, releases
}

func openSessionStores(ctx, startup context.Context, cfg config, q *queue.Store, accounting docstore.Accounting, logger *slog.Logger) (*sessionstore.Store, sessionprivacy.Store, *docstore.Store, func(), error) {
	pool, err := openPostgresPool(startup, cfg.databaseURL)
	if err != nil {
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("could not open session Postgres pool")
	}
	store := sessionstore.New(pool, q)
	store.SecondError = cfg.session.chunkRecovery.on()
	store.DisableRepeatCheck = cfg.session.disableRepeatCheck
	store.DisableAmbientIdleOnly = cfg.session.disableAmbientIdleOnly
	store.SecondTranscriber = cfg.session.secondTranscriber
	store.KeepStagedAudio = cfg.session.keepStagedAudio
	cfg.session.parts.log(logger)
	if stall := cfg.postFenceStall; stall > 0 {
		store.AfterFence = func(ctx context.Context, handle string) {
			slog.Warn("go_batch_fault_post_fence_stall", "handle", handle, "stall", stall)
			select {
			case <-time.After(stall):
			case <-ctx.Done():
			}
		}
	}
	// Admission holds a per-owner privacy transaction while intake uses the
	// session pool, so the two cannot exhaust each other's connections.
	privacyPool, err := openPostgresPool(startup, cfg.databaseURL)
	if err != nil {
		pool.Close()
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("could not open session privacy Postgres pool")
	}
	docs, err := docstore.Open(ctx, docstore.Config{Project: cfg.firestoreProject, Database: cfg.firestoreDatabase}, accounting)
	if err != nil {
		pool.Close()
		privacyPool.Close()
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("could not open session document adapter")
	}
	deletions, err := docstore.OpenDeletionReader(ctx, docstore.Config{Project: cfg.firestoreProject, Database: cfg.firestoreDatabase}, accounting)
	if err != nil {
		pool.Close()
		privacyPool.Close()
		return nil, sessionprivacy.Store{}, nil, nil, errors.Join(err, docs.Close())
	}
	store.ReadDeletion = deletions.Deleted
	store.ReadServerTextOff = func(ctx context.Context, live docstore.Live) (bool, error) {
		return deletions.ServerTextOff(ctx, live, cfg.identityStage)
	}
	closeRuntime := func() {
		if closeErr := deletions.Close(); closeErr != nil {
			logger.Warn("could not close session deletion reader")
		}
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
	if readyErr := errors.Join(privacy.Ready(startup), privacy.PurgeReady(startup)); readyErr != nil {
		closeRuntime()
		return nil, sessionprivacy.Store{}, nil, nil, errors.New("session privacy schema is unavailable")
	}
	store.NativeDocs = docs
	return store, privacy, docs, closeRuntime, nil
}

// v3Waker bounds the wake: a publication holds its session while it runs, and Python's
// sweep covers a wake that fails.
func v3Waker(outbox batchfollow.SessionOutbox, steps *prometheus.CounterVec) func(context.Context, queue.Admitting, session.Session) {
	return func(ctx context.Context, a queue.Admitting, row session.Session) {
		ctx, cancel := context.WithTimeout(ctx, time.Second)
		defer cancel()
		outcome := "ok"
		if err := outbox.WakeV3(ctx, a, row); err != nil {
			outcome = "error"
			slog.WarnContext(ctx, "go_batch_v3_wake", "cause", sessionFailureCause(err))
		}
		steps.WithLabelValues("v3_wake", outcome).Inc()
	}
}

func openSessionOutbox(ctx context.Context, dispatch batchfollow.Dispatch, writer batchconv.SessionWriter, opts ...option.ClientOption) (batchfollow.SessionOutbox, error) {
	outbox := batchfollow.SessionOutbox{Docs: writer.Docs, Count: writer.Count}
	if dispatch.Queue != "" {
		// Active Python outbox rows retain their short queue names. Resolve
		// them in the same project and location as the configured queue.
		parts := summaryQueuePath.FindStringSubmatch(dispatch.Queue)
		if parts == nil {
			return outbox, batchfollow.ErrConfiguration
		}
		client, err := cloudtasks.NewService(ctx, opts...)
		if err != nil {
			return outbox, errors.New("could not open session summary task adapter")
		}
		// The shared Python outbox stores a bare name. NamedTasks rebuilds the parent.
		dispatch.Queue = parts[3]
		outbox.Policy.Default = dispatch
		outbox.Tasks = &batchfollow.NamedTasks{Client: client, Project: parts[1], Location: parts[2]}
	}
	return outbox, nil
}

func (s *sessionRuntime) startVendors(ctx context.Context, group *sync.WaitGroup) {
	// Both routes pin connections in the same queue pool. Together they must
	// leave the original pool free, so vendorConcurrency bounds their sum.
	shared := make(chan struct{}, s.vendorConcurrency-s.sonioxConcurrency)
	for route, adapter := range s.vendors {
		slots := shared
		if route == session.Soniox && s.sonioxConcurrency > 0 {
			slots = make(chan struct{}, s.sonioxConcurrency)
		}
		group.Go(func() { s.gpu.runVendor(ctx, route, adapter, slots) })
	}
}

func (s *sessionRuntime) run(ctx context.Context, logger *slog.Logger) {
	if s == nil {
		return
	}
	var group sync.WaitGroup
	s.startSessionLoops(ctx, logger, &group)
	if s.chunkRecovery.on() && len(s.vendors) > 0 {
		group.Go(func() {
			l := &leader{dsn: s.ages.leader.dsn, secondError: true}
			defer l.Close(ctx)
			s.tick(ctx, logger, "second_error", time.Minute, func(ctx context.Context) error {
				pass, cancel := context.WithTimeout(ctx, 50*time.Second)
				defer cancel()
				if !l.Acquire(pass) {
					return nil
				}
				return s.store.RetrySecondErrors(pass, l.conn)
			})
		})
	}
	if s.chunkRecovery.walk() {
		group.Go(func() { s.recoverChunks(ctx, logger) })
	}
	s.chunkCounter.start(ctx, &group, func(every time.Duration, pass func(context.Context) error) {
		s.tick(ctx, logger, "chunk_retention", every, pass)
	})
	group.Go(func() { s.tick(ctx, logger, "summary", 10*time.Second, s.summarize) })
	group.Go(func() { s.tick(ctx, logger, "retention_seed", 10*time.Second, s.retentionPass) })
	if s.audio != nil {
		group.Go(func() { s.tick(ctx, logger, "session_audio", time.Minute, s.saveAudio) })
	}
	if s.nativeRecord {
		group.Go(func() { s.tick(ctx, logger, "promote", time.Second, s.promote) })
	}
	group.Go(func() { s.tick(ctx, logger, "compute_expiry", 15*time.Second, s.expireCompute) })
	group.Go(func() { s.tick(ctx, logger, "reopen_hidden", time.Minute, s.store.ReopenHidden) })
	group.Go(func() { s.tick(ctx, logger, "overdue_speech", 5*time.Minute, s.store.ResolveOverdueSpeech) })
	if soniox, ok := s.vendors[session.Soniox].(*speech.ReservedSoniox); ok {
		group.Go(func() { s.tick(ctx, logger, "soniox_staging", 30*time.Second, soniox.SweepStaging) })
	}
	group.Go(func() { s.tick(ctx, logger, "privacy_purge", 15*time.Second, s.purger.pass) })
	group.Go(func() { s.tick(ctx, logger, "unpublished_sessions", time.Minute, s.ages.refreshUnpublished) })
	s.sample(ctx, logger, &group)
	if s.gpu.routes != nil {
		group.Go(func() { s.tick(ctx, logger, "foreground_demand", time.Minute, s.gpu.routes.refreshForeground) })
		group.Go(func() { s.tick(ctx, logger, "route_depth", time.Minute, s.gpu.routes.refresh) })
	}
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

func (s *sessionRuntime) expireCompute(ctx context.Context) error {
	return errors.Join(s.store.ExpireAuthorized(ctx, s.gpu.attemptCap()), s.gpu.cohere.sweep(ctx))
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
				logger.Warn("session log pass failed", "operation", operation, "error_class", errorClass(err))
			}
		}
	}
}

// errorClass names the innermost error type (and a Postgres SQLSTATE) without the message, so the log
// never carries an id or row data. It descends errors.Join and other multi-errors to their first leaf.
func errorClass(err error) string {
	if pg, ok := errors.AsType[*pgconn.PgError](err); ok {
		return fmt.Sprintf("%T/%s", pg, pg.Code)
	}
	for {
		if next := errors.Unwrap(err); next != nil {
			err = next
			continue
		}
		var multi interface{ Unwrap() []error }
		if !errors.As(err, &multi) {
			return fmt.Sprintf("%T", err)
		}
		var next error
		for _, candidate := range multi.Unwrap() {
			if candidate != nil {
				next = candidate
				break
			}
		}
		if next == nil {
			return fmt.Sprintf("%T", err)
		}
		err = next
	}
}

// Only a runtime with a matching handler and a managed profile resolver can
// opt in. Production construction leaves nativeSummary nil.
func (s *sessionRuntime) summaryOutbox(enqueue func(queue.NewJob) (queue.Job, error)) batchfollow.SessionOutbox {
	if s.nativeSummary != nil {
		return s.nativeSummary.producer(enqueue)
	}
	return s.outbox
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
			return scope.WithEnqueue(work, func(a queue.Admitting, enqueue func(queue.NewJob) (queue.Job, error)) error {
				return s.store.Summarize(work, a, target, now, s.summaryOutbox(enqueue))
			})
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
