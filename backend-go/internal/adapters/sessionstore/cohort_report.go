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

//go:embed summary_cohort_deletions.sql
var cohortDeletionsSQL string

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
// DeletedObligations is the `deleted_in_window` count: sessions deleted in the
// window, from migration 020's identifier-free counter, read by one fixed
// statement in the same snapshot after the cohort rows. It is nil only when
// that read failed, which must be treated as unknown.
type CohortSnapshot struct {
	Rows               []CohortRow
	DeletedObligations *int64
}

// ReadSummaryCohort observes one snapshot. Even on success the only exit
// from this transaction is rollback, before any output can be published.
func ReadSummaryCohort(ctx context.Context, conn *pgx.Conn, start time.Time) (report CohortSnapshot, err error) {
	// One snapshot for both reads. A delete that commits after the first
	// statement is invisible to the second, so rows and counter cannot disagree.
	tx, err := conn.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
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
	var deleted int64
	if err = tx.QueryRow(ctx, cohortDeletionsSQL, start).Scan(&deleted); err != nil {
		return CohortSnapshot{}, err
	}
	report.DeletedObligations = &deleted
	return report, nil
}

const unpublishedLimit = 10000

// UnpublishedSessions counts sessions whose finished text has waited over an
// hour to reach a conversation, split by whether that conversation exists yet.
// Refused and deleted work is not owed. The scan stops at unpublishedLimit.
func (s *Store) UnpublishedSessions(ctx context.Context, now time.Time) (create, update int64, err error) {
	err = s.pool.QueryRow(ctx, `SELECT count(*) FILTER (WHERE conversation_id IS NULL), count(*) FILTER (WHERE conversation_id IS NOT NULL)
		FROM (SELECT s.conversation_id FROM sessions s
			WHERE s.deleted_at IS NULL AND s.empty_at IS NULL AND s.dirty_since < $1::timestamptz-interval '1 hour'
			  AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=s.uid AND p.refused)
			  AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
			    AND (p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))
			      OR (p.conversation_id='' AND p.finished_at IS NULL)))
			LIMIT $2) owed`, now, unpublishedLimit).Scan(&create, &update)
	return create, update, err
}
