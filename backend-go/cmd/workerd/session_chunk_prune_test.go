package main

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

func TestChunkPruneFlags(t *testing.T) {
	want := pruneOptions{pause: 500 * time.Millisecond, policy: sessionstore.RetentionPolicy{
		Age: 21 * 24 * time.Hour, Rows: 500, DryRun: true, StatementTimeout: 5 * time.Second}}
	if got, err := pruneFlags(nil); err != nil || got != want {
		t.Errorf("defaults: %+v %v", got, err)
	}
	want = pruneOptions{batches: 3, dsn: "url", policy: sessionstore.RetentionPolicy{
		Age: sessionstore.RetentionFloor, Rows: 1000, StatementTimeout: 100 * time.Millisecond}}
	if got, err := pruneFlags(strings.Fields("--execute --days 14 --batch-rows 1000 --batches 3 --pause-ms 0 --statement-timeout-ms 100 --dsn url")); err != nil || got != want {
		t.Errorf("all: %+v %v", got, err)
	}
	for _, args := range []string{"--days 13", "--days 0", "--days 3651", "--days 21d", "--batch-rows 0", "--batch-rows 1001", "--batches -1",
		"--pause-ms -1", "--pause-ms 60001", "--statement-timeout-ms 99", "--statement-timeout-ms 30001", "--apply", "--execute now"} {
		if got, err := pruneFlags(strings.Fields("--execute " + args)); err == nil || got != (pruneOptions{}) {
			t.Errorf("accepted %s: %+v", args, got)
		}
	}
}

func TestChunkPruneCommand(t *testing.T) {
	ctx := t.Context()
	b := newRetentionBench(t)
	env := envLookup(map[string]string{"DATABASE_URL": b.url})
	// main routes the name, and bad arguments stop before the database.
	if err := run(ctx, []string{"session-chunks-retention", "--days", "1"}, slog.New(slog.DiscardHandler)); err == nil || !strings.Contains(err.Error(), "--days 14") {
		t.Fatal(err)
	}
	command := func(args string, want pruneTotals, left int) {
		t.Helper()
		var out bytes.Buffer
		err := runChunkRetention(ctx, strings.Fields("--pause-ms 0 "+args), env, &out)
		var got pruneTotals
		if decodeErr := json.Unmarshal(out.Bytes(), &got); err != nil || decodeErr != nil || got != want || b.left(t) != left {
			t.Fatalf("%s: %s %v %v, %d rows left", args, out.String(), err, decodeErr, b.left(t))
		}
		if strings.Contains(out.String(), "private") {
			t.Fatal("printed a row", out.String())
		}
	}
	command("", pruneTotals{DryRun: true, Batches: 1, Eligible: 25, Complete: true}, 30)
	command("--batch-rows 10 --batches 2", pruneTotals{DryRun: true, Batches: 2, Eligible: 20}, 30)
	command("--execute --batch-rows 10 --batches 1", pruneTotals{Batches: 1, Eligible: 10, Deleted: 10}, 20)

	// The background count does not get in the way. A second operator does.
	background := &leader{dsn: b.url, retention: true}
	t.Cleanup(func() { background.Close(context.WithoutCancel(ctx)) })
	operator := &leader{dsn: b.url, prune: true}
	t.Cleanup(func() { operator.Close(context.WithoutCancel(ctx)) })
	if !background.Acquire(ctx) || !operator.Acquire(ctx) {
		t.Fatal("no lock")
	}
	if err := runChunkRetention(ctx, []string{"--execute"}, env, io.Discard); err == nil || b.left(t) != 20 {
		t.Fatal("two operators ran at once", err)
	}
	operator.Close(ctx)

	// A session that someone holds is skipped and counted.
	tx, err := b.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(ctx, "SELECT FROM sessions FOR UPDATE"); err != nil {
		t.Error(err)
	}
	command("--execute", pruneTotals{Batches: 1, Eligible: 15, Skipped: 15, Complete: true}, 20)
	if err = tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	// --dsn wins over the environment. Recent rows stay.
	env = envLookup(map[string]string{})
	command("--execute --dsn "+b.url, pruneTotals{Batches: 1, Eligible: 15, Deleted: 15, Complete: true}, 5)

	if err = runChunkRetention(ctx, nil, env, io.Discard); err == nil {
		t.Fatal("ran without a database")
	}
	b.exec(t, "DROP TABLE recordings")
	if err = runChunkRetention(ctx, []string{"--execute", "--dsn", b.url}, env, io.Discard); err == nil || b.left(t) != 5 {
		t.Fatal(err)
	}
}
