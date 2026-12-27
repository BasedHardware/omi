package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"regexp"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// PostgreSQL binds timestamps at microsecond precision. Refuse lossy starts
// and Go's permissive one-digit hour and comma variants of RFC3339.
var cohortUTC = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|\+00:00)$`)

func cohortStart(args []string, now time.Time) (time.Time, error) {
	if len(args) != 1 || !cohortUTC.MatchString(args[0]) {
		return time.Time{}, errors.New("expected one RFC3339 UTC cohort start")
	}
	start, err := time.Parse(time.RFC3339, args[0])
	if err != nil || start.Year() == 0 || now.Before(start.Add(18*time.Minute)) {
		return time.Time{}, errors.New("invalid or immature cohort window")
	}
	return start.UTC(), nil
}

func runSummaryCohort(ctx context.Context, args []string, lookup lookupEnv, out io.Writer) error {
	start, err := cohortStart(args, time.Now())
	if err != nil {
		return err
	}
	raw, _ := lookup("DATABASE_URL")
	if !validDatabaseURL(raw) {
		return errors.New("invalid cohort database configuration")
	}
	cfg, err := pgxpool.ParseConfig(raw)
	if err != nil {
		return errors.New("invalid cohort database configuration")
	}
	ctx, cancel := context.WithTimeout(ctx, 50*time.Second)
	defer cancel()
	if err = pg.DetectDisconnects(ctx, cfg.ConnConfig); err != nil {
		return err
	}
	conn, err := pgx.ConnectConfig(ctx, cfg.ConnConfig)
	if err != nil {
		return errors.New("cohort connection failed")
	}
	report, err := sessionstore.ReadSummaryCohort(ctx, conn, start)
	cleanup, stop := pg.Cleanup(ctx, 3*time.Second)
	defer stop()
	err = errors.Join(err, conn.Close(cleanup))
	if err != nil {
		var dbErr *pgconn.PgError
		if errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &dbErr) && (dbErr.Code == "57014" || dbErr.Code == "55P03")) {
			return errors.New("cohort timed out, stop without retry")
		}
		return errors.New("cohort unavailable")
	}
	return writeSummaryCohort(out, report)
}

func writeSummaryCohort(out io.Writer, report sessionstore.CohortSnapshot) error {
	if len(report.Rows) == 0 || report.DeletedObligations == nil || *report.DeletedObligations != 0 {
		return errors.New("cohort unknown")
	}
	// Older binaries emit the same aggregates without checking deletions.
	// Mark every row only after the snapshot's zero count is verified.
	type verifiedRow struct {
		sessionstore.CohortRow
		DeletionCheckPassed bool `json:"deletion_check_passed"`
	}
	rows := make([]verifiedRow, len(report.Rows))
	for i, row := range report.Rows {
		rows[i] = verifiedRow{CohortRow: row, DeletionCheckPassed: true}
	}
	if err := json.NewEncoder(out).Encode(rows); err != nil {
		return errors.New("cohort output failed")
	}
	return nil
}
