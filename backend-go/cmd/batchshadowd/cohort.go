package main

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
)

// Only the migration command marks the budget table, after the queue and sink
// migrations succeed. Reading the catalog comment needs no additional runtime grant.
const markShadowDatabaseSQL = `; COMMENT ON TABLE batch_shadow_read_budget IS 'batchshadowd dedicated database v1'`

// Every shadow evidence table cascades from these dedicated queue tenants. Seed the
// family's previous-cohort reconciliation before launching workers or a Firestore
// reader, including when the new cohort is empty.
func (rt runtime) eraseRemovedOwners(ctx context.Context) error {
	var marked bool
	err := rt.budget.pool.QueryRow(ctx, `SELECT COALESCE(
		pg_catalog.obj_description(pg_catalog.to_regclass('batch_shadow_read_budget'), 'pg_class')
		= 'batchshadowd dedicated database v1', false)`).Scan(&marked)
	if err != nil || !marked {
		return errors.New("shadow database marker required for cohort reconciliation")
	}
	cohort := append([]string{}, rt.config.cohort...)
	rows, err := rt.budget.pool.Query(ctx, "SELECT uid FROM queue_tenants WHERE uid <> ALL($1::text[])", cohort)
	if err != nil {
		return errors.New("shadow cohort reconciliation failed")
	}
	removed, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return errors.New("shadow cohort reconciliation failed")
	}
	if len(removed) == 0 {
		return nil
	}
	cleanup := shadow.Service{
		Queue: rt.store, Sink: rt.sink,
		Config: shadow.Config{PreviousCohort: removed},
	}
	rt.m.postgresCall()
	if _, err := cleanup.IngestPass(ctx); err != nil {
		return errors.New("shadow owner erase failed")
	}
	return nil
}
