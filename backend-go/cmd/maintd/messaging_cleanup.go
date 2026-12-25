package main

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/messagingstore"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// The environment variables of messaging-cleanup. The retention key is the Python job's.
const (
	keyMessagingRetention = "OMI_MESSAGING_RETENTION_DAYS"
	keyMessagingLimit     = "MAINTD_MESSAGING_LIMIT"
	keyMessagingExamine   = "MAINTD_MESSAGING_EXAMINE"
)

const (
	messagingLimit        = 100
	messagingExamineTimes = 10
	maxExamine            = 100 * rules.MaxPage
	awaitPoll             = 500 * time.Millisecond
	// A 10s SIGTERM window also needs up to 3s for claim release and time to close stores.
	drainTime = 6 * time.Second
)

// messagingCleanup is the hourly messaging retention cleanup: the Go form of
// `python -m utils.messaging.maintenance`.
func messagingCleanup() subcommand {
	return subcommand{
		name:    "messaging-cleanup",
		summary: "delete expired link proofs, silent unknown identities, old completed inbox rows and expired waitlist entries",
		keys:    append([]string{keyMessagingRetention, keyMessagingLimit, keyMessagingExamine}, sharedKeys()...),
		run:     runMessagingCleanup,
	}
}

type messagingCleanupConfig struct {
	stores stores
	policy messagingmaint.Config
}

// readMessagingCleanup parses the whole configuration before anything is opened, so a
// retention below the floor stops the run with no store touched and no job admitted.
func readMessagingCleanup(lookup lookupEnv) (messagingCleanupConfig, error) {
	raw, set := lookup(keyMessagingRetention)
	retention, err := rules.ParseRetention(raw, set)
	if err != nil {
		return messagingCleanupConfig{}, failed(reasonConfiguration, err)
	}
	limit, err := intSetting(lookup, keyMessagingLimit, messagingLimit, 1, rules.MaxPage)
	if err != nil {
		return messagingCleanupConfig{}, err
	}
	examine, err := intSetting(lookup, keyMessagingExamine, messagingExamineTimes*limit, limit, maxExamine)
	if err != nil {
		return messagingCleanupConfig{}, err
	}
	budget, err := rules.NewBudget(limit, examine)
	if err != nil {
		return messagingCleanupConfig{}, failed(reasonConfiguration, err)
	}
	shared, err := readStores(lookup)
	if err != nil {
		return messagingCleanupConfig{}, err
	}
	return messagingCleanupConfig{stores: shared, policy: messagingmaint.Config{Retention: retention, Budget: budget}}, nil
}

func runMessagingCleanup(ctx context.Context, d deps) error {
	cfg, err := readMessagingCleanup(d.lookup)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(ctx, cfg.stores.timeout)
	defer cancel()
	docs, err := docstore.Open(ctx, cfg.stores.firestore)
	if err != nil {
		return failed(reasonStore, err)
	}
	defer closeDocs(d, docs)
	kinds := []queue.Kind{messagingmaint.Declaration(messagingstore.Causes()...)}
	jobs, err := queue.Open(ctx, cfg.stores.databaseURL, oneShotPolicy(), kinds, nil, d.clock)
	if err != nil {
		return failed(reasonStore, err)
	}
	defer jobs.Close()
	// maintd never migrates: the queue's schema belongs to the binary that owns the queue.
	if readyErr := jobs.Ready(ctx); readyErr != nil {
		return failed(reasonMigrations, readyErr)
	}
	adapter := messagingstore.Store{Docs: docs}
	service, err := messagingmaint.New(jobs, adapter, d.clock, cfg.policy)
	if err != nil {
		return failed(reasonConfiguration, err)
	}
	admitted, err := service.Admit(ctx, messagingmaint.TickAt(d.clock.Now()))
	if err != nil {
		return failed(reasonStore, err)
	}
	final, err := work(ctx, d, jobs, map[string]queue.Handler{messagingmaint.Kind: service}, admitted.Key, drainTime)
	if err != nil {
		return err
	}
	return reportMessagingCleanup(d, final)
}

func closeDocs(d deps, docs *docstore.Store) {
	if err := docs.Close(); err != nil {
		d.log.Warn("firestore close failed")
	}
}

// work runs workers for the given handlers until the job at key is terminal, then drains
// them. On a deadline or a signal it drains first, so the claim is handed back for the
// next run instead of waiting out its lease.
func work(ctx context.Context, d deps, jobs *queue.Store, handlers map[string]queue.Handler, key string, grace time.Duration) (queue.Job, error) {
	if err := ctx.Err(); err != nil {
		return queue.Job{}, failed(reasonTimeout, err)
	}
	// The signal ends await. Drain stops intake and owns handler cancellation
	// so it can snapshot active leases before any interrupted handler exits.
	parent := context.WithoutCancel(ctx)
	workers, err := queue.Start(parent, jobs, handlers, func(error) {
		d.log.Warn("queue worker reported an error")
	})
	if err != nil {
		return queue.Job{}, failed(reasonConfiguration, err)
	}
	defer workers.Stop()
	final, awaitErr := await(ctx, d, jobs, key)
	drainCtx, cancel := context.WithTimeout(parent, grace)
	defer cancel()
	if drainErr := workers.Drain(drainCtx); drainErr != nil {
		return final, failed(reasonDrain, errors.Join(drainErr, awaitErr))
	}
	return final, awaitErr
}

// await polls the job until it has an outcome.
func await(ctx context.Context, d deps, jobs *queue.Store, key string) (queue.Job, error) {
	for {
		job, err := jobs.Get(ctx, key)
		switch {
		case err != nil && ctx.Err() != nil:
			return queue.Job{}, failed(reasonTimeout, ctx.Err())
		case err != nil:
			return queue.Job{}, failed(reasonStore, err)
		case job.Outcome != nil:
			return job, nil
		}
		select {
		case <-ctx.Done():
			return queue.Job{}, failed(reasonTimeout, ctx.Err())
		case <-d.clock.After(awaitPoll):
		}
	}
}

// reportMessagingCleanup writes the run's one log line, counts only, and turns the job's
// outcome into the process result.
func reportMessagingCleanup(d deps, job queue.Job) error {
	receipt, _ := messagingmaint.Stored(job.Checkpoint)
	fields := []any{
		"tick", job.Subject, "outcome", string(*job.Outcome), "step", job.Step, "attempts", job.Attempts,
		"retention_days", receipt.RetentionDays,
	}
	for _, pass := range messagingmaint.Passes() {
		tally := receipt.Passes[pass]
		fields = append(fields, string(pass)+"_removed", tally.Removed, string(pass)+"_examined", tally.Examined)
	}
	if job.Reason != nil {
		fields = append(fields, "cause", string(*job.Reason))
	}
	if *job.Outcome != queue.TerminalSuccess {
		d.log.Error("messaging cleanup", fields...)
		return failed(reasonJob, errors.New("messaging cleanup job did not succeed"))
	}
	d.log.Info("messaging cleanup", fields...)
	return nil
}
