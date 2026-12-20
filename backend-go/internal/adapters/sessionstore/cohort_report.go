package sessionstore

import (
	"context"
	_ "embed"
	"errors"
	"regexp"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

//go:embed summary_cohort.sql
var cohortSQL string

// CohortRow contains only the aggregate columns of the reviewed query.
// A null revision preserves missing coverage for Pipeline's decision.
type CohortRow struct {
	Cutoff            time.Time `json:"cutoff"`
	Kind              string    `json:"kind"`
	Revision          *string   `json:"revision"`
	Eligible          int64     `json:"eligible"`
	OnTime            int64     `json:"on_time"`
	Late              int64     `json:"late"`
	Pending           int64     `json:"pending"`
	Terminal          int64     `json:"terminal"`
	Unobserved        int64     `json:"unobserved"`
	CommittedAttempts int64     `json:"committed_attempts"`
	CommittedRetries  int64     `json:"committed_retries"`
	DeliverySeconds   []float64 `json:"delivery_seconds_p50_p90"`
}

var cohortRevision = regexp.MustCompile("^[0-9a-f]{40}$")

// CohortSnapshot keeps the query result and its erasure evidence together.
// DeletedObligations must cover the entire window in the same database snapshot.
// The current SQL only sees survivors, so it leaves this nil even for balanced rows.
type CohortSnapshot struct {
	Rows               []CohortRow
	DeletedObligations *int64
}

// ReadSummaryCohort observes one snapshot. Even on success the only exit
// from this transaction is rollback, before any output can be published.
func ReadSummaryCohort(ctx context.Context, conn *pgx.Conn, start time.Time) (report CohortSnapshot, err error) {
	tx, err := conn.BeginTx(ctx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		return CohortSnapshot{}, err
	}
	defer func() {
		cleanup, cancel := pg.Cleanup(ctx, 3*time.Second)
		defer cancel()
		err = errors.Join(err, tx.Rollback(cleanup))
	}()
	if _, err = tx.Exec(ctx, "SET LOCAL statement_timeout = '30s'; SET LOCAL lock_timeout = '2s'"); err != nil {
		return CohortSnapshot{}, err
	}
	rows, err := tx.Query(ctx, cohortSQL, start)
	if err != nil {
		return CohortSnapshot{}, err
	}
	report.Rows, err = pgx.CollectRows(rows, pgx.RowToStructByPos[CohortRow])
	if err != nil {
		return CohortSnapshot{}, err
	}
	for i := range report.Rows {
		r := &report.Rows[i]
		r.Cutoff = r.Cutoff.UTC()
		if r.Kind != "external_upload" && r.Kind != "native_record" && r.Kind != "wal" {
			return CohortSnapshot{}, errors.New("invalid cohort kind")
		}
		if r.Revision != nil && !cohortRevision.MatchString(*r.Revision) {
			return CohortSnapshot{}, errors.New("invalid cohort revision")
		}
	}
	return report, nil
}
