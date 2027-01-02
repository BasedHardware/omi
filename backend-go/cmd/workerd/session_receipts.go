package main

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"slices"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	edgerules "github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type receiptConfig struct {
	host, port, password, project, database string
	tls                                     bool
	tlsCA                                   string
}

func (r *receiptConfig) read(lookup lookupEnv) error {
	r.host, _ = lookup("REDIS_DB_HOST")
	r.port, _ = lookup("REDIS_DB_PORT")
	r.password, _ = lookup("REDIS_DB_PASSWORD")
	var err error
	if r.tls, r.tlsCA, err = redisx.TLSFromEnv(func(k string) string { v, _ := lookup(k); return v }); err != nil {
		return err
	}
	r.project, _ = lookup("OMI_FLAGS_FIRESTORE_PROJECT")
	r.database, _ = lookup("OMI_FLAGS_FIRESTORE_DATABASE")
	if r.host == "" && r.port == "" {
		return nil // No Redis on older installs. apid's Postgres poller covers them.
	}
	if r.host == "" || r.port == "" || r.project == "" {
		return errors.New("session receipt wakes require Redis host and port and a flag project")
	}
	return nil
}

// flagSnapshot reads the flag rules this replica holds. Nil means the deployment names no flag store.
type flagSnapshot func(context.Context) edgerules.FlagSnapshot

func openReceiptWakes(ctx context.Context, cfg config, store *sessionstore.Store, primary *docstore.Store, registry *prometheus.Registry, logger *slog.Logger) (flagSnapshot, func(), error) {
	r := cfg.session.receipts
	if r.host == "" {
		return nil, func() {}, nil
	}
	if !slices.Contains([]string{"prod", "dev", "local", "offline"}, cfg.identityStage) {
		return nil, nil, errors.New("session receipt wakes require OMI_ENV_STAGE")
	}
	redis, err := redisx.New(redisx.Config{Addr: net.JoinHostPort(r.host, r.port), Password: r.password, TLS: r.tls, TLSCA: r.tlsCA})
	if err != nil {
		return nil, nil, errors.New("invalid session receipt Redis configuration")
	}
	docs, err := docstore.Open(ctx, docstore.Config{Project: r.project, Database: r.database})
	if err != nil {
		if closeErr := redis.Close(); closeErr != nil {
			logger.Warn("could not close session receipt Redis")
		}
		return nil, nil, errors.New("cannot open session receipt flag store")
	}
	primary.OnPrivacyCommits(privacywindow.New(redis, clock.System{}, cfg.firestoreProject, cfg.firestoreDatabase).Invalidate)
	flags := edgestore.NewFlags(edgestore.FlagsConfig{Docs: docs, Redis: redis, VersionKey: edgestore.FlagsVersionKey}, clock.System{}, logger)
	outcomes := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_receipt_wakes_total",
		Help: "Best-effort Go Batch receipt wake outcomes after commit."}, []string{"outcome"})
	registry.MustRegister(outcomes)
	store.ReceiptCandidates = func(ctx context.Context, owner string, ids []string) {
		// No retries or detached work under the tenant lock. A lost hint costs
		// at most another tick of the apid session poller.
		ctx, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
		defer cancel()
		if !syncreceipts.LongPollEnabled(flags.WorkerSnapshot(ctx), owner) {
			return
		}
		if err := wakeFinished(ctx, store, redis, cfg.identityStage, owner, ids); err != nil {
			outcomes.WithLabelValues("error").Inc()
		} else {
			outcomes.WithLabelValues("checked").Inc()
		}
	}
	return flags.WorkerSnapshot, func() {
		if err := redis.Close(); err != nil {
			logger.Warn("could not close session receipt Redis")
		}
		if err := docs.Close(); err != nil {
			logger.Warn("could not close session receipt flag store")
		}
	}, nil
}

func wakeFinished(ctx context.Context, store *sessionstore.Store, redis *redisx.Client, stage, owner string, ids []string) error {
	var candidates []sessionstore.Upload
	slices.Sort(ids)
	for _, id := range slices.Compact(ids) {
		if syncreceipts.SessionHandle(id) {
			candidates = append(candidates, sessionstore.Upload{UID: owner, Handle: id})
		}
	}
	finished, err := store.Finished(ctx, candidates)
	if err != nil {
		return err
	}
	for _, upload := range finished {
		if err := syncreceipts.Publish(ctx, redis, stage, upload.UID, upload.Handle); err != nil {
			return err
		}
	}
	return nil
}
