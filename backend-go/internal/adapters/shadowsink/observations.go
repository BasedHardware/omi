package shadowsink

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Cursor returns the tenant's high-water mark, or zero time on first use.
func (s *Sink) Cursor(ctx context.Context, a queue.Admitting, owner string) (time.Time, error) {
	var cursor time.Time
	err := s.admitting(ctx, a, owner, func(tx pgx.Tx) error {
		err := tx.QueryRow(ctx, "SELECT cursor FROM shadow_cursors WHERE owner=$1", owner).Scan(&cursor)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return dbError("read shadow cursor", err)
		}
		return nil
	})
	return cursor, err
}

// SetCursor advances the high-water mark and refreshes that cursor's retention age.
func (s *Sink) SetCursor(ctx context.Context, a queue.Admitting, owner string, at time.Time) error {
	return s.admitting(ctx, a, owner, func(tx pgx.Tx) error {
		if err := ensureTenant(ctx, tx, owner); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `
			INSERT INTO shadow_cursors (owner, cursor, updated_at) VALUES ($1,$2,$3)
			ON CONFLICT (owner) DO UPDATE SET cursor=greatest(shadow_cursors.cursor, EXCLUDED.cursor),
				updated_at=greatest(shadow_cursors.updated_at, EXCLUDED.updated_at)`,
			owner, at, s.clock.Now())
		if err != nil {
			return dbError("advance shadow cursor", err)
		}
		return nil
	})
}

// RecordAdmission stores the unit's admission and the current ledger usage evidence.
// An empty unit records only the ledger, so a usage refresh creates no admission.
func (s *Sink) RecordAdmission(ctx context.Context, a queue.Admitting, owner string, row shadow.LedgerRow, unit string, outcome shadow.AdmissionOutcome) error {
	return s.admitting(ctx, a, owner, func(tx pgx.Tx) error {
		if err := ensureTenant(ctx, tx, owner); err != nil {
			return err
		}
		now := s.clock.Now()
		if err := recordLedger(ctx, tx, owner, row, now); err != nil || unit == "" {
			return err
		}
		_, err := tx.Exec(ctx, `
			INSERT INTO shadow_units (owner, unit, content_key, admitted_at, outcome)
			VALUES ($1,$2,$3,$4,$5)
			ON CONFLICT (owner, unit) DO UPDATE SET outcome=EXCLUDED.outcome
			WHERE shadow_units.content_key=EXCLUDED.content_key
				AND shadow_units.outcome='input_incomplete'`,
			owner, unit, row.ContentKey, now, outcome)
		if err != nil {
			return dbError("record shadow admission", err)
		}
		return nil
	})
}

func recordLedger(ctx context.Context, tx pgx.Tx, owner string, row shadow.LedgerRow, now time.Time) error {
	// Python binds all sibling segment IDs in the same ledger write (backend/database/batch_pipeline_intake.py:346-372).
	_, err := tx.Exec(ctx, `
		INSERT INTO shadow_ledger (owner, content_key, usage_seconds, update_time, expected_units)
		VALUES ($1,$2,$3,$4,$5)
		ON CONFLICT (owner, content_key) DO UPDATE SET
			usage_seconds=coalesce(EXCLUDED.usage_seconds, shadow_ledger.usage_seconds),
			update_time=EXCLUDED.update_time,
			expected_units=greatest(shadow_ledger.expected_units, EXCLUDED.expected_units)
		WHERE EXCLUDED.update_time >= shadow_ledger.update_time`,
		owner, row.ContentKey, row.UsageCommittedSeconds, now, len(row.SegmentIDs))
	if err != nil {
		return dbError("record shadow ledger", err)
	}
	return nil
}

// RecordPython appends job and result snapshots. Each entity keeps its own source
// timestamp, including when only one side of the observation arrived.
func (s *Sink) RecordPython(ctx context.Context, a queue.Admitting, owner string, jobs []shadow.PythonJob, results []shadow.PythonResult) error {
	for _, job := range jobs {
		if job.OwnerID != "" && job.OwnerID != owner {
			return queue.ErrState
		}
	}
	return s.admitting(ctx, a, owner, func(tx pgx.Tx) error {
		if len(jobs)+len(results) == 0 {
			return nil
		}
		if err := ensureTenant(ctx, tx, owner); err != nil {
			return err
		}
		now := s.clock.Now()
		for _, job := range jobs {
			if err := recordJob(ctx, tx, owner, job, now); err != nil {
				return err
			}
		}
		for _, result := range results {
			if err := recordResult(ctx, tx, owner, result, now); err != nil {
				return err
			}
		}
		return nil
	})
}

func recordJob(ctx context.Context, tx pgx.Tx, owner string, job shadow.PythonJob, now time.Time) error {
	// A missing document has no source update time. Order that point-in-time observation
	// by when it was read. Keep capture/duration as Python float8 values.
	_, err := tx.Exec(ctx, `
		WITH observation AS (
			INSERT INTO python_observations
				(owner, unit, state, attempt, vendor_attempts, held, held_speech, job_exists, update_time, read_at, route)
			VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$13)
		)
		UPDATE shadow_units SET capture_at_py=$11, duration_py=$12, python_updated_at=$9
		WHERE owner=$1 AND unit=$2 AND $8 AND (python_updated_at IS NULL OR python_updated_at<=$9)`,
		owner, job.SegmentID, job.State, job.Attempt, job.VendorAttempts, job.Held,
		job.HeldSpeechSeconds, job.Exists, observedAt(job.UpdateTime, now), now, job.CaptureAt, job.DurationSeconds, job.Route)
	if err != nil {
		return dbError("record Python job observation", err)
	}
	return nil
}

func recordResult(ctx context.Context, tx pgx.Tx, owner string, result shadow.PythonResult, now time.Time) error {
	// Python commits these ordering fields with the result (backend/utils/batch_pipeline/merge.py:940-980).
	_, err := tx.Exec(ctx, `
		INSERT INTO python_observations
			(owner, unit, log_sequence, previous, late, committed_at, result_exists, update_time, read_at)
		VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)`,
		owner, result.SegmentID, result.LogSequence, result.PreviousSegmentID, result.LateCapture,
		result.CommittedAt, result.Exists, observedAt(result.UpdateTime, now), now)
	if err != nil {
		return dbError("record Python result observation", err)
	}
	return nil
}

func observedAt(source, read time.Time) time.Time {
	if source.IsZero() {
		return read
	}
	return source
}

// EraseOwner deletes this owner's shadow evidence. Store.Erase also cascades to it and
// commits the tombstone that prevents future writes.
func (s *Sink) EraseOwner(ctx context.Context, a queue.Admitting, owner string) error {
	return s.admitting(ctx, a, owner, func(tx pgx.Tx) error {
		_, err := tx.Exec(ctx, `
			WITH units AS (DELETE FROM shadow_units WHERE owner=$1),
				go_decisions AS (DELETE FROM shadow_go_decisions WHERE owner=$1),
				python AS (DELETE FROM python_observations WHERE owner=$1),
				cursors AS (DELETE FROM shadow_cursors WHERE owner=$1)
			DELETE FROM shadow_ledger WHERE owner=$1`, owner)
		if err != nil {
			return dbError("erase shadow owner", err)
		}
		return nil
	})
}

// Purge deletes shadow rows strictly older than before and returns the total removed.
func (s *Sink) Purge(ctx context.Context, before time.Time) (int, error) {
	var count int
	err := s.pool.QueryRow(ctx, `
		WITH units AS (DELETE FROM shadow_units WHERE admitted_at<$1 RETURNING 1),
			go_decisions AS (DELETE FROM shadow_go_decisions WHERE done_at<$1 RETURNING 1),
			python AS (DELETE FROM python_observations WHERE read_at<$1 RETURNING 1),
			cursors AS (DELETE FROM shadow_cursors WHERE updated_at<$1 RETURNING 1),
			ledger AS (DELETE FROM shadow_ledger WHERE update_time<$1 RETURNING 1)
		SELECT (SELECT count(*) FROM units) + (SELECT count(*) FROM go_decisions)
			+ (SELECT count(*) FROM python) + (SELECT count(*) FROM cursors) + (SELECT count(*) FROM ledger)`,
		before).Scan(&count)
	if err != nil {
		return 0, dbError("purge shadow evidence", err)
	}
	return count, nil
}
