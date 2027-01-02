package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"io"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

type pruneOptions struct {
	policy  sessionstore.RetentionPolicy
	batches int // 0 is the whole table
	pause   time.Duration
	dsn     string
}

// pruneTotals is all the command prints. It names no row.
type pruneTotals struct {
	DryRun   bool `json:"dry_run"`
	Batches  int  `json:"batches"`
	Eligible int  `json:"eligible"`
	Deleted  int  `json:"deleted"`
	Skipped  int  `json:"skipped"`
	Failed   int  `json:"failed_batches"`
	// Complete means the walk reached the end of the table and no batch failed.
	Complete bool `json:"complete"`
}

func pruneFlags(args []string) (pruneOptions, error) {
	var o pruneOptions
	f := flag.NewFlagSet("session-chunks-retention", flag.ContinueOnError)
	f.SetOutput(io.Discard)
	execute := f.Bool("execute", false, "")
	days := f.Int("days", retentionDays, "")
	pause := f.Int("pause-ms", int(retentionPause/time.Millisecond), "")
	timeout := f.Int("statement-timeout-ms", int(retentionTimeout/time.Millisecond), "")
	f.IntVar(&o.policy.Rows, "batch-rows", retentionRows, "")
	f.IntVar(&o.batches, "batches", 0, "")
	f.StringVar(&o.dsn, "dsn", "", "")
	if f.Parse(args) != nil || f.NArg() != 0 || *days < int(sessionstore.RetentionFloor/(24*time.Hour)) || *days > 3650 ||
		o.policy.Rows < 1 || o.policy.Rows > sessionstore.MaxRetentionRows || o.batches < 0 ||
		*pause < 0 || *pause > 60000 || *timeout < 100 || *timeout > 30000 {
		return pruneOptions{}, errors.New("expected --days 14..3650, --batch-rows 1..1000, --batches 0 or more, --pause-ms 0..60000 and --statement-timeout-ms 100..30000")
	}
	o.policy.DryRun = !*execute
	o.policy.Age = time.Duration(*days) * 24 * time.Hour
	o.policy.StatementTimeout = time.Duration(*timeout) * time.Millisecond
	o.pause = time.Duration(*pause) * time.Millisecond
	return o, nil
}

// runChunkRetention counts the chunk rows that retention may delete, and deletes them only with --execute.
// It works on the connection that holds its lock, so two operators cannot delete at once.
func runChunkRetention(ctx context.Context, args []string, lookup lookupEnv, out io.Writer) error {
	o, err := pruneFlags(args)
	if err != nil {
		return err
	}
	if o.dsn == "" {
		o.dsn, _ = lookup("DATABASE_URL")
	}
	// Never print the URL or a PostgreSQL diagnostic: either can hold a secret or a row's key.
	if !validDatabaseURL(o.dsn) {
		return errors.New("invalid session database configuration")
	}
	lock := &leader{dsn: o.dsn, prune: true}
	defer lock.Close(ctx)
	if !lock.Acquire(ctx) {
		return errors.New("session database unavailable, or another session-chunks-retention is running")
	}
	totals, err := o.walk(ctx, sessionstore.New(nil, nil), lock)
	if encodeErr := json.NewEncoder(out).Encode(totals); encodeErr != nil {
		return encodeErr
	}
	switch {
	case ctx.Err() != nil:
		return errors.New("session-chunks-retention interrupted")
	case errors.Is(err, sessionstore.ErrRetentionSchema):
		return err
	case err != nil:
		return errors.New("session-chunks-retention stopped after repeated failures, check database load and limits")
	}
	return nil
}

func (o pruneOptions) walk(ctx context.Context, store *sessionstore.Store, lock *leader) (pruneTotals, error) {
	totals := pruneTotals{DryRun: o.policy.DryRun}
	var at sessionstore.RetentionCursor
	for failures := 0; o.batches == 0 || totals.Batches < o.batches; {
		if totals.Batches > 0 {
			if err := pauseRecovery(ctx, o.pause); err != nil {
				return totals, err
			}
		}
		batch, err := store.PruneChunks(ctx, lock.conn, time.Now(), &at, o.policy)
		totals.Batches++
		totals.Eligible += batch.Eligible
		totals.Deleted += batch.Deleted
		if !o.policy.DryRun {
			totals.Skipped += batch.Eligible - batch.Deleted
		}
		failures++
		if err == nil {
			failures = 0
		} else {
			totals.Failed++
		}
		if errors.Is(err, sessionstore.ErrRetentionSchema) || failures == retentionFailures {
			return totals, err
		}
		if batch.Done {
			totals.Complete = totals.Failed == 0
			return totals, nil
		}
	}
	return totals, nil
}
