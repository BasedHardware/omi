package main

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// Each try holds up writers for at most its 500 ms lock limit per table.
const (
	privacyMigrationPause = 5 * time.Second
	privacyMigrationRoom  = 10 * time.Second
)

var errPrivacyMigrationLock = errors.New("privacy_migration_lock_timeout")

func migrateSession(ctx context.Context, databaseURL string) error {
	pool, err := openPostgresPool(ctx, databaseURL)
	if err != nil {
		return err
	}
	defer pool.Close()
	if err := sessionstore.New(pool, nil).Migrate(ctx); err != nil {
		return err
	}
	return migratePrivacy(ctx, sessionprivacy.New(pool))
}

// migratePrivacy tries again after a lost lock race, with a pause so queued writers drain first.
// It stops while the context still has time for one more try.
func migratePrivacy(ctx context.Context, store sessionprivacy.Store) error {
	for {
		err := store.Migrate(ctx)
		if pg, ok := errors.AsType[*pgconn.PgError](err); !ok || pg.Code != "55P03" {
			return err
		}
		if deadline, bounded := ctx.Deadline(); !bounded || time.Until(deadline) < privacyMigrationRoom {
			return errPrivacyMigrationLock
		}
		select {
		case <-ctx.Done():
			return errPrivacyMigrationLock
		case <-time.After(privacyMigrationPause):
		}
	}
}
