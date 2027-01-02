package sessionstore

import (
	"context"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// migrated holds the schema every test of this package starts from. testStore gives each test
// its own copy, so the migrations run once per run of the package instead of once per test.
var migrated = pgtest.NewTemplate(migrateTestSchema)

func TestMain(m *testing.M) {
	if err := docstoretest.TakeHost(); err != nil {
		panic(err)
	}
	m.Run()
	if err := migrated.Drop(); err != nil {
		panic(err)
	}
}

func migrateTestSchema(ctx context.Context, url string) error {
	if err := queuetest.Migrate(ctx, url); err != nil {
		return err
	}
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		return err
	}
	defer pool.Close()
	s := New(pool, nil)
	// Migrating twice must be harmless.
	if err := errors.Join(s.Migrate(ctx), s.Migrate(ctx)); err != nil {
		return err
	}
	if err := s.Ready(ctx); err == nil || !strings.Contains(err.Error(), "sessionprivacy.Migrate") {
		return fmt.Errorf("missing publication dependency: %w", err)
	}
	for _, file := range []string{"002_privacy.sql", "004_purge.sql", "005_refused_staging.sql", "008_purge_wait.sql"} {
		raw, err := os.ReadFile("../sessionprivacy/migrations/" + file)
		if err != nil {
			return err
		}
		if _, err := pool.Exec(ctx, string(raw)); err != nil {
			return fmt.Errorf("%s: %w", file, err)
		}
	}
	return nil
}
