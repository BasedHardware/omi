// Command batcherasereplay reapplies authorized erase intents to an offline restore.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var errMoreObjectVersions = batchobjects.ErrPrefixProgress

type replayConfig struct {
	databaseURL string
	database    string
	bucket      string
	syncBucket  string
	namespace   string
}

func main() { os.Exit(mainResult()) }

func mainResult() int {
	parent, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	ctx, cancel := context.WithTimeout(parent, 30*time.Minute)
	defer cancel()
	cfg := replayConfig{databaseURL: os.Getenv("BATCH_RESTORE_DATABASE_URL")}
	flag.StringVar(&cfg.database, "database", "", "name of the isolated restored database")
	flag.StringVar(&cfg.bucket, "bucket", "", "batch object bucket")
	flag.StringVar(&cfg.syncBucket, "sync-bucket", "", "optional syncing object bucket")
	flag.StringVar(&cfg.namespace, "namespace", "", "batch object namespace")
	flag.Parse()
	if err := run(ctx, cfg, os.Stdin); err != nil {
		slog.Error("Batch restore replay incomplete. Keep admission closed.")
		return 1
	}
	if _, err := fmt.Fprintln(os.Stdout, "Batch restore replay complete."); err != nil {
		return 1
	}
	return 0
}

func (cfg replayConfig) postgres() (*pgxpool.Config, error) {
	pool, err := pgxpool.ParseConfig(cfg.databaseURL)
	if err != nil || cfg.databaseURL == "" || cfg.database == "" || pool.ConnConfig.Database != cfg.database ||
		cfg.bucket == "" || (cfg.namespace != "batch_pipeline_prod" && cfg.namespace != "batch_pipeline_dev") {
		return nil, errors.New("batch restore: explicit restored database, bucket and namespace required")
	}
	return pool, nil
}

func run(ctx context.Context, cfg replayConfig, input io.Reader) error {
	journal, err := decodeJournal(input)
	if err != nil {
		return err
	}
	postgres, err := cfg.postgres()
	if err != nil {
		return err
	}
	pool, err := pgxpool.NewWithConfig(ctx, postgres)
	if err != nil {
		return err
	}
	defer pool.Close()
	store, err := queue.Open(ctx, cfg.databaseURL, offlineQueueConfig(), batch.Declarations(), nil, clock.System{})
	if err != nil {
		return err
	}
	defer store.Close()
	if readyErr := store.Ready(ctx); readyErr != nil {
		return readyErr
	}
	if readyErr := batchstore.New(pool, nil).Ready(ctx); readyErr != nil {
		return readyErr
	}
	service, err := gcs.NewService(ctx)
	if err != nil {
		return err
	}
	objects := batchobjects.Store{Objects: service.Objects, Bucket: cfg.bucket, SyncBucket: cfg.syncBucket, Namespace: cfg.namespace}
	return replay(ctx, journal, batch.Eraser{
		Queue: store, Backend: batchobjects.OfflineRestore{Pool: pool, Storage: objects}, Objects: objects,
	})
}

func offlineQueueConfig() queue.Config {
	// Queue only runs Tenant, EraseJob and EraseQueue in this command.
	return queue.Config{
		Lease: time.Minute, Backoff: time.Second, GateTimeout: time.Hour, GateAbandoned: "restore",
		MaxAttempts: 1, DeterministicMax: 1, ReconcileMax: 1, Workers: 1,
	}
}
