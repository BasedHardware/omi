package shadow

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func (s *Service) ingestOwner(ctx context.Context, owner string, progress *ownerProgress, pass *Pass) error {
	rescan := !s.Clock.Now().Before(progress.rescanAt)
	if progress.ingestStarted.IsZero() {
		progress.ingestStarted = s.Clock.Now()
	}
	floor := progress.ingestOverlapFloor
	if rescan {
		floor = time.Time{}
	}
	cursor, rows, full, err := s.ledgerPage(ctx, owner, &progress.ingest, floor, rescan)
	if err != nil {
		return err
	}
	for i, row := range rows {
		if err := s.ingestRow(ctx, owner, row, pass); err != nil {
			return err
		}
		if !endsTimestampGroup(rows, i) {
			continue
		}
		if row.CreatedAt.After(cursor) {
			cursor = row.CreatedAt
			if err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
				return s.Sink.SetCursor(ctx, sc.Admitting(), owner, cursor)
			}); err != nil {
				return err
			}
		}
		if full {
			progress.ingest.after = row.CreatedAt
		}
	}
	if !full {
		progress.ingest.after = time.Time{}
		// Once the page walk catches up, age out the overlap even if no
		// new ledger row advances the stored cursor.
		progress.ingestOverlapFloor = progress.ingestStarted.Add(-overlap)
		progress.ingestStarted = time.Time{}
		if rescan {
			progress.rescanAt = s.Clock.Now().Add(rescanPeriod)
		}
	}
	return nil
}

// A timestamp-only cursor must never skip another row with the same timestamp.
func endsTimestampGroup(rows []LedgerRow, i int) bool {
	return i+1 == len(rows) || !rows[i].CreatedAt.Equal(rows[i+1].CreatedAt)
}

func (s *Service) ledgerPage(
	ctx context.Context, owner string, progress *ledgerProgress, floor time.Time, scanLookback bool,
) (time.Time, []LedgerRow, bool, error) {
	var cursor time.Time
	var rows []LedgerRow
	limit := max(2, progress.limit)
	err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		var err error
		cursor, err = s.Sink.Cursor(ctx, sc.Admitting(), owner)
		if err != nil {
			return err
		}
		after := progress.after
		if after.IsZero() {
			after = s.Clock.Now().Add(-lookback)
			if !scanLookback && !cursor.IsZero() {
				after = cursor.Add(-overlap)
			}
			if floor.After(after) {
				after = floor
			}
		}
		// Reserve the query's upper bound, including the minimum charge for an
		// empty query. C0 supplies no read metadata to refund against.
		if budgetErr := s.take(limit); budgetErr != nil {
			return budgetErr
		}
		rows, err = s.Python.Ledger(ctx, sc.Admitting(), owner, after, limit)
		return err
	})
	if err != nil {
		return time.Time{}, nil, false, err
	}
	if len(rows) < limit {
		progress.limit = max(2, len(rows)+1)
		return cursor, rows, false, nil
	}
	progress.limit = min(500, limit*2)
	// Keep the final timestamp for the next page in case the page split a tie.
	last := rows[len(rows)-1].CreatedAt
	end := len(rows) - 1
	for end > 0 && rows[end-1].CreatedAt.Equal(last) {
		end--
	}
	if end == 0 && limit == 500 {
		return cursor, nil, false, errors.New("shadow: ledger page has no distinct cursor boundary")
	}
	return cursor, rows[:end], true, nil
}

func (s *Service) ingestRow(ctx context.Context, owner string, row LedgerRow, pass *Pass) error {
	// backend/database/batch_pipeline_intake.py:354-370 pins protocol and namespace.
	if row.Protocol != batchProtocol || row.Namespace != s.Config.Namespace {
		return nil
	}
	jobs, err := s.lookupJobs(ctx, owner, row.SegmentIDs)
	if err != nil {
		return err
	}
	if err := s.recordIngestJobs(ctx, owner, jobs); err != nil {
		return err
	}
	units, incomplete := Plan(row, jobs)
	for _, missing := range incomplete {
		if err := s.recordAdmission(ctx, owner, row, missing.SegmentID, InputIncomplete); err != nil {
			return err
		}
		pass.Incomplete++
	}
	for _, unit := range units {
		outcome, err := s.admit(ctx, owner, unit)
		if err != nil {
			return err
		}
		if err := s.recordAdmission(ctx, owner, row, unit.ID, outcome); err != nil {
			return err
		}
		if outcome == Replayed {
			pass.Replayed++
		} else {
			pass.Admitted++
		}
	}
	return nil
}

func (s *Service) recordIngestJobs(ctx context.Context, owner string, jobs []PythonJob) error {
	return s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		if err := s.checkDeletion(ctx, sc.Admitting(), owner); err != nil {
			return err
		}
		if len(jobs) == 0 {
			return nil
		}
		return s.Sink.RecordPython(ctx, sc.Admitting(), owner, jobs, nil)
	})
}

// Ordinary polls advance the usage cursor. The daily repair also picks up
// settlement written in place after the recent ingest overlap has passed.
func (s *Service) observeUsage(ctx context.Context, owner string, progress *ownerProgress) error {
	now := s.Clock.Now()
	if !now.Before(progress.usageRescanAt) {
		progress.usage.after = now.Add(-lookback)
		progress.usageRescanAt = now.Add(rescanPeriod)
	}
	_, rows, _, err := s.ledgerPage(ctx, owner, &progress.usage, time.Time{}, true)
	if err != nil {
		return err
	}
	if err := s.recordUsage(ctx, owner, rows); err != nil {
		return err
	}
	if len(rows) != 0 {
		progress.usage.after = rows[len(rows)-1].CreatedAt
	}
	return nil
}

func (s *Service) recordUsage(ctx context.Context, owner string, rows []LedgerRow) error {
	// Projection settles the charge on the same ledger row
	// (backend/database/batch_pipeline_projection.py:1494-1519).
	settled := slices.DeleteFunc(slices.Clone(rows), func(row LedgerRow) bool {
		return row.Protocol != batchProtocol || row.Namespace != s.Config.Namespace || row.UsageCommittedSeconds == nil
	})
	if len(settled) == 0 {
		return nil
	}
	return s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		if err := s.checkDeletion(ctx, sc.Admitting(), owner); err != nil {
			return err
		}
		// An empty unit refreshes only the upload's ledger evidence in shadowsink.
		for _, row := range settled {
			if err := s.Sink.RecordAdmission(ctx, sc.Admitting(), owner, row, "", Replayed); err != nil {
				return err
			}
		}
		return nil
	})
}
