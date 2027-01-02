package main

import (
	"context"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// sessionSchema is the database workerd's migrations leave. Each test gets its own copy, so the
// migrations run once per run of the package instead of once per test. TestMain drops it.
var sessionSchema = pgtest.NewTemplate(func(ctx context.Context, url string) error {
	if err := queuetest.Migrate(ctx, url); err != nil {
		return err
	}
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		return err
	}
	defer pool.Close()
	if err := sessionstore.New(pool, nil).Migrate(ctx); err != nil {
		return err
	}
	return sessionprivacy.New(pool).Migrate(ctx)
})
