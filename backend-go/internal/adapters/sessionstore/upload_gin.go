package sessionstore

import (
	"context"
	"errors"
	"log/slog"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

const tuneUploadGIN = "024_attempt_upload_gin_limit.sql"

func applySessionMigration(ctx context.Context, tx pgx.Tx, name, sql string) error {
	if name != tuneUploadGIN {
		return pg.ApplyMigration(ctx, tx, sql)
	}
	// Release the failed statement's locks and clear the aborted state before
	// retrying. A successful ALTER and the receipt still commit together.
	for attempt := 1; attempt <= 3; attempt++ {
		err := pgx.BeginFunc(ctx, tx, func(sp pgx.Tx) error {
			return pg.ApplyMigration(ctx, sp, sql)
		})
		if err == nil {
			slog.Info("upload GIN tuning", "outcome", "staged", "attempt", attempt)
			return nil
		}
		var e *pgconn.PgError
		if !errors.As(err, &e) || e.Code != "55P03" || tx.Conn().PgConn().TxStatus() != 'T' {
			return err
		}
		if attempt == 3 {
			slog.Warn("upload GIN tuning", "outcome", "skipped_lock_timeout", "attempt", attempt)
			return nil
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-(clock.System{}).After(time.Second):
		}
	}
	return nil
}
