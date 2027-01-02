// Command workerd runs Omi queue workers and exposes private operational endpoints.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"
	"time"
	_ "time/tzdata" // Resolve recorded capture timezones even without host zoneinfo.

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncjobs"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	startupTimeout = 30 * time.Second
	// migrationTimeout stays under the migration Job's 120 s deadline.
	migrationTimeout = 90 * time.Second
)

func main() {
	logger := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, os.Args[1:], logger)
	cancel()
	if err != nil {
		logger.Error("workerd stopped", "reason", err.Error())
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string, logger *slog.Logger) error {
	if len(args) > 0 && (args[0] == "recording-import" || args[0] == "repair-10783") {
		return recordingMaintenance(ctx, args, os.LookupEnv, os.Stdout)
	}
	if len(args) == 1 && args[0] == "recording-replay" {
		return recordingReplay(ctx, os.LookupEnv, os.Stdin, os.Stdout)
	}
	if len(args) > 0 && args[0] == "owe-audio" {
		return runOweAudio(ctx, args[1:], os.LookupEnv, os.Stdout)
	}
	if len(args) > 0 && args[0] == "session-chunks-retention" {
		return runChunkRetention(ctx, args[1:], os.LookupEnv, os.Stdout)
	}
	if len(args) > 0 && args[0] == "summary-cohort" {
		return runSummaryCohort(ctx, args[1:], os.LookupEnv, os.Stdout)
	}
	if len(args) == 1 && args[0] == "preflight" {
		return runPreflight(ctx, os.LookupEnv, os.Stdout, livePreflightProbes())
	}
	if len(args) == 1 && (args[0] == "migration-plan" || args[0] == "migrate-additive") {
		return installSchema(ctx, args[0], os.LookupEnv, os.Stdout)
	}
	migrate := len(args) == 1 && args[0] == "migrate"
	if len(args) != 0 && !migrate {
		return errors.New("usage: workerd [migrate|migration-plan|migrate-additive|preflight|recording-replay|owe-audio [options]|session-chunks-retention [options]|summary-cohort <S>]")
	}
	return startWorkerd(ctx, logger, migrate)
}

func startWorkerd(ctx context.Context, logger *slog.Logger, migrate bool) error {
	cfg, err := readConfig(os.LookupEnv, migrate)
	if err != nil {
		return err
	}

	kinds := cfg.session.profile.kinds()
	registry := prometheus.NewRegistry()
	metrics := newQueueMetrics(registry, kinds, cfg.policy.GateAbandoned)

	limit := startupTimeout
	if migrate {
		limit = migrationTimeout
	}
	startup, endStartup := context.WithTimeout(ctx, limit)
	// Session vendors pin a Tenant connection across storage and HTTP.
	// The concurrency limit is zero when the session runtime is disabled.
	cfg.policy.ExtraConns = cfg.session.vendorConcurrency
	store, err := queue.Open(startup, cfg.databaseURL, cfg.policy, kinds, metrics, clock.System{})
	if err != nil {
		reportQueueError(logger, "open", err)
		endStartup()
		return errors.New("could not open PostgreSQL queue")
	}
	if migrate {
		defer store.Close()
		defer endStartup()
		return migrateWorkerd(startup, store, cfg.databaseURL, logger)
	}
	return serveWorkerd(ctx, startup, endStartup, cfg, store, registry, logger)
}

func migrateWorkerd(ctx context.Context, store *queue.Store, databaseURL string, logger *slog.Logger) error {
	if err := store.Migrate(ctx); err != nil {
		reportQueueError(logger, "migrate", err)
		return errors.New("could not migrate PostgreSQL queue")
	}
	if err := migrateSession(ctx, databaseURL); err != nil {
		if errors.Is(err, errPrivacyMigrationLock) {
			return errPrivacyMigrationLock
		}
		return errors.New("could not migrate PostgreSQL session log")
	}
	return nil
}

func serveWorkerd(ctx, startup context.Context, endStartup context.CancelFunc, cfg config, store *queue.Store, registry *prometheus.Registry, logger *slog.Logger) error {
	if readyErr := store.Ready(startup); readyErr != nil {
		reportQueueError(logger, "ready", readyErr)
		endStartup()
		store.Close()
		return errors.New("could not verify PostgreSQL queue schema; check connectivity and migration state")
	}
	maintenance, err := openFinalizationRuntime(ctx, startup, cfg, store, logger, registry)
	if err != nil {
		endStartup()
		store.Close()
		return err
	}
	defer func() {
		if closeErr := maintenance.close(); closeErr != nil {
			logger.Warn("could not close finalization adapters")
		}
	}()
	var sessionLog *sessionRuntime
	if cfg.session.edgeKey != "" {
		sessionLog, err = openSessionRuntime(ctx, startup, cfg, store, registry, logger)
		if err != nil {
			endStartup()
			store.Close()
			return err
		}
		defer sessionLog.close()
		cfg.sessionHandler = sessionLog.handler
	}

	intake, err := openIntakeServer(cfg.intake, cfg.sessionHandler)
	if err != nil {
		endStartup()
		store.Close()
		return err
	}

	eraseServer, closeErase, err := openEraseServer(startup, cfg, store, logger)
	endStartup()
	if err != nil {
		store.Close()
		return err
	}
	defer closeErase()

	// The signal context tells serve when to shut down. It must not be the
	// parent passed to Start: that would cancel in-flight handlers before Drain
	// can let them finish for SHUTDOWN_SECONDS.
	workerCtx, cancelWorkers := workerParent(ctx)
	defer cancelWorkers()
	handlers := cfg.session.profile.bind(sessionLog, maintenance, cfg.session.summaryBasisPoints)
	registerBatchAdmission(registry, sessionLog)
	workers, err := queue.Start(workerCtx, store, handlers, func(err error) {
		reportQueueError(logger, "worker", err)
	})
	if err != nil {
		reportQueueError(logger, "start_workers", err)
		store.Close()
		return errors.New("could not start queue workers")
	}
	customerWait := newCustomerWaitCollector(store)
	registry.MustRegister(newStrandedCollector(workers), customerWait)

	return serve(ctx, cfg, store, workers, registry, func(ctx context.Context) {
		runWorkerMaintenance(ctx, logger, &maintenance, sessionLog, customerWait)
	}, func(mux *http.ServeMux) {
		if status := maintenance.finalizationStatusHandler(cfg); status != nil {
			mux.Handle("POST "+finalizationStatusPath, status)
		}
		maintenance.registerSyncFinalizationControls(mux, cfg, idtoken.Validate)
		if cfg.syncJobs != nil {
			mux.Handle("POST "+syncjobs.Path, cfg.syncJobs)
		}
	}, tlsListener{server: eraseServer, name: "queue erase", cert: cfg.erase.cert, key: cfg.erase.key}, intake)
}

// workerParent stays live when the signal context is cancelled. Drain cancels
// handler contexts itself, after the grace, and only then refunds leases.
// Values from the signal context are kept; its cancellation is not.
func workerParent(signal context.Context) (context.Context, context.CancelFunc) {
	return context.WithCancel(context.WithoutCancel(signal))
}

func runWorkerMaintenance(ctx context.Context, logger *slog.Logger, maintenance *finalizationRuntime, session *sessionRuntime, customerWait *customerWaitCollector) {
	var group sync.WaitGroup
	group.Go(func() { maintenance.run(ctx, logger) })
	group.Go(func() {
		runMaintenance(ctx, time.Minute, func() {
			if err := customerWait.refresh(ctx); err != nil && ctx.Err() == nil {
				logger.Warn("queue metrics pass failed", "operation", "customer_wait")
			}
		})
	})
	session.run(ctx, logger)
	group.Wait()
}
