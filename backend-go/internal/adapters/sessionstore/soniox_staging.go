package sessionstore

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
)

// SonioxStagingGrace is how long a recorded Soniox path stays reserved for its
// pass before the sweep may delete it. It must exceed the vendor lease.
const SonioxStagingGrace = 15 * time.Minute

// RecordSonioxStaging durably notes a remote Soniox path before the pass can
// lose it, so a crash or database outage leaves a deletion duty behind.
func (s *Store) RecordSonioxStaging(ctx context.Context, path string) error {
	_, err := s.pool.Exec(ctx, `INSERT INTO soniox_staging(path,retry_at)
		VALUES ($1,statement_timestamp()+$2::interval) ON CONFLICT (path) DO NOTHING`, path, SonioxStagingGrace)
	return err
}

// ForgetSonioxStaging drops the duty after the remote DELETE succeeded.
func (s *Store) ForgetSonioxStaging(ctx context.Context, path string) error {
	_, err := s.pool.Exec(ctx, "DELETE FROM soniox_staging WHERE path=$1", path)
	return err
}

// DueSonioxStaging claims up to limit paths whose pass ended without a
// confirmed DELETE and defers each by the grace, so replicas share the sweep
// and a failing DELETE is retried at most once per grace.
func (s *Store) DueSonioxStaging(ctx context.Context, limit int) ([]string, error) {
	rows, err := s.pool.Query(ctx, `UPDATE soniox_staging SET retry_at=statement_timestamp()+$2::interval
		WHERE path IN (SELECT path FROM soniox_staging WHERE retry_at<=statement_timestamp()
			ORDER BY retry_at LIMIT $1 FOR UPDATE SKIP LOCKED)
		RETURNING path`, limit, SonioxStagingGrace)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowTo[string])
}
