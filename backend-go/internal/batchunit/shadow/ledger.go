package shadow

import (
	"context"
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
	// The stored cursor is only a timestamp, so it moves to one when every row there is
	// recorded: a later row, or the end of the walk, shows the timestamp is finished.
	settle := func(at time.Time) error {
		if !at.After(cursor) {
			return nil
		}
		cursor = at
		return s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
			return s.Sink.SetCursor(ctx, sc.Admitting(), owner, at)
		})
	}
	recorded := progress.ingest.after.At
	for _, row := range rows {
		if row.CreatedAt.After(recorded) {
			if err := settle(recorded); err != nil {
				return err
			}
		}
		if err := s.ingestRow(ctx, owner, row, pass); err != nil {
			return err
		}
		recorded = row.CreatedAt
		if full {
			progress.ingest.after = LedgerCursor{At: row.CreatedAt, ContentKey: row.ContentKey}
		}
	}
	if !full {
		if err := settle(recorded); err != nil {
			return err
		}
		progress.ingest.after = LedgerCursor{}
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

// ledgerPage reads the next page of a walk. The row cursor carries the content key, so a page
// may end inside a run of equal timestamps.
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
		if after.At.IsZero() {
			after.At = s.Clock.Now().Add(-lookback)
			if !scanLookback && !cursor.IsZero() {
				after.At = cursor.Add(-overlap)
			}
			if floor.After(after.At) {
				after.At = floor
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
	return cursor, rows, true, nil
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
		progress.usage.after = LedgerCursor{At: now.Add(-lookback)}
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
		last := rows[len(rows)-1]
		progress.usage.after = LedgerCursor{At: last.CreatedAt, ContentKey: last.ContentKey}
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
