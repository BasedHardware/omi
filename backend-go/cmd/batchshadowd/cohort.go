package main

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
)

// Every shadow evidence table cascades from these dedicated queue tenants. Seed the
// family's previous-cohort reconciliation before launching workers or a Firestore
// reader, including when the new cohort is empty.
func (rt runtime) eraseRemovedOwners(ctx context.Context) error {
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
