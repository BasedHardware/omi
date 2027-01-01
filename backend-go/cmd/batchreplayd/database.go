package main

import (
	"context"
	"crypto/rand"
	"errors"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const replayLease = 120 * time.Second

type replayDatabase struct {
	queue          *queue.Store
	pool           *pgxpool.Pool
	docs, observer *docstore.Store
}

func openReplayDatabase(ctx context.Context, url, emulator, seedEndpoint string) (*replayDatabase, error) {
	if !validLocal(emulator) || !validLocal(seedEndpoint) {
		return nil, errors.New("replay requires loopback Firestore")
	}
	policy := queue.Config{Lease: replayLease, Backoff: 10 * time.Millisecond, BudgetDelay: time.Minute,
		GateTimeout: time.Hour, GateAbandoned: "gate_abandoned", MaxAttempts: 3, DeterministicMax: 2, ReconcileMax: 3, Workers: 1}
	q, err := queue.Open(ctx, url, policy, nil, nil, clock.System{})
	if err != nil {
		return nil, err
	}
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		q.Close()
		return nil, err
	}
	db := &replayDatabase{queue: q, pool: pool}
	if migrationErr := q.Migrate(ctx); migrationErr != nil {
		return nil, errors.Join(migrationErr, db.close())
	}
	project := "demo-batch-" + strings.ToLower(rand.Text())
	db.docs, err = docstore.Open(ctx, docstore.Config{Project: project, Emulator: emulator})
	if err != nil {
		return nil, errors.Join(err, db.close())
	}
	db.observer, err = docstore.Open(ctx, docstore.Config{Project: project, Emulator: seedEndpoint})
	if err != nil {
		return nil, errors.Join(err, db.close())
	}
	return db, nil
}

func (k *replayDatabase) close() error {
	var err error
	if k.docs != nil {
		err = k.docs.Close()
	}
	if k.observer != nil {
		err = errors.Join(err, k.observer.Close())
	}
	k.pool.Close()
	k.queue.Close()
	return err
}
