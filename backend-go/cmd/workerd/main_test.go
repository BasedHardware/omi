package main

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// The schemas this package's tests start from. Each test gets its own copy of one, so the
// migrations run once per run of the package instead of once per test.
var (
	queueSchema   = pgtest.NewTemplate(queuetest.Migrate)
	sessionSchema = pgtest.NewTemplate(func(ctx context.Context, url string) error {
		if err := queuetest.Migrate(ctx, url); err != nil {
			return err
		}
		return migrateSession(ctx, url)
	})
)

func TestMain(m *testing.M) {
	if err := docstoretest.TakeHost(); err != nil {
		panic(err)
	}
	m.Run()
	if err := errors.Join(queueSchema.Drop(), sessionSchema.Drop()); err != nil {
		panic(err)
	}
}
