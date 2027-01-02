package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

var (
	errLeadershipUnavailable = errors.New("shadow leadership unavailable")
	errLeadershipLost        = errors.New("shadow leadership lost")
)

// A dedicated session holds this lock until all shadow work on the replica stops.
// The two-integer key space is distinct from queue's single-bigint keys.
func acquireLeader(ctx context.Context, pool *pgxpool.Pool) (*pgx.Conn, error) {
	conn, err := pool.Acquire(ctx)
	if err != nil {
		return nil, errors.New("shadow leadership connection failed")
	}
	session := conn.Hijack()
	var locked bool
	if err := session.QueryRow(ctx, "SELECT pg_try_advisory_lock(1651733352, 1)").Scan(&locked); err != nil {
		return nil, errors.Join(errors.New("shadow leadership query failed"), closeLeader(ctx, session))
	}
	if !locked {
		return nil, errors.Join(errLeadershipUnavailable, closeLeader(ctx, session))
	}
	return session, nil
}

func closeLeader(ctx context.Context, session *pgx.Conn) error {
	cleanup, cancel := pg.Cleanup(ctx, 3*time.Second)
	defer cancel()
	if session.Close(cleanup) != nil {
		return errors.New("shadow leadership close failed")
	}
	return nil
}

// watchLeader calls lost before it reports that the session is gone.
func watchLeader(ctx context.Context, session *pgx.Conn, lost func(), m *metrics) error {
	ticker := time.NewTicker(2 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			probe, cancel := context.WithTimeout(ctx, 2*time.Second)
			m.postgresCall()
			err := session.Ping(probe)
			cancel()
			// Only the end of ctx cancels the probe, so any other error is a lost session,
			// even when ctx ended just after it.
			if err != nil && !errors.Is(err, context.Canceled) {
				lost()
				return errLeadershipLost
			}
		}
	}
}
