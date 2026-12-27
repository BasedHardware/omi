package main

import (
	"context"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func openDueReads(ctx context.Context, store *sessionstore.Store, q *queue.Store, cfg *pgxpool.Config) error {
	cfg.MinConns, cfg.MinIdleConns, cfg.MaxConns = 0, 0, 1
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return err
	}
	tenants, err := q.OpenTenantPool(ctx)
	if err != nil {
		pool.Close()
		return err
	}
	store.DueReads, store.DueTenants = pool, tenants
	return nil
}
