package shadow

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	overlap       = 10 * time.Minute
	lookback      = 48 * time.Hour
	rescanPeriod  = 24 * time.Hour
	batchProtocol = "batch_v1"
	maxLookup     = 100
	maxWalk       = 200
)

// ErrBudgetSpent means the pass stopped before issuing a read it could not reserve.
var ErrBudgetSpent = errors.New("shadow: read budget spent")

// ReadBudget reserves up to the specified number of document reads. The binary supplies
// the same budget to both passes. A false result makes no reservation.
type ReadBudget interface {
	Take(reads int) bool
}

// Config controls a leader's passes. PreviousCohort carries owners removed before this
// process started, since C0's per-owner sink has no owner listing operation.
type Config struct {
	Cohort, PreviousCohort []string
	Namespace              string
	MaxUnitsPerPass        int
}

// Pass reports aggregate, identifier-free outcomes for one pass.
type Pass struct {
	Admitted, Replayed, Incomplete, Deleting, Removed, Observed int
}

// Service runs the shadow's passes. Use one service per leader, and do not copy it after
// use. Update Config between passes to change the cohort.
type Service struct {
	Queue  *queue.Store
	Python PythonState
	Sink   Sink
	Units  Units
	Clock  clock.Clock
	Budget ReadBudget
	Config Config

	mu     sync.Mutex
	owners map[string]*ownerProgress
}

type ownerProgress struct {
	ingest, usage      ledgerProgress
	rescanAt           time.Time
	observed           string
	walkHead, walkNext string
	walkSequence       int64
}

type ledgerProgress struct {
	after time.Time
	limit int
}

// IngestPass reads committed ledger rows and admits their units.
func (s *Service) IngestPass(ctx context.Context) (Pass, error) {
	return s.runPass(ctx, false)
}

// ObservePass follows the result chain and reads current usage from the ledger.
func (s *Service) ObservePass(ctx context.Context) (Pass, error) {
	return s.runPass(ctx, true)
}

func (s *Service) runPass(ctx context.Context, observe bool) (Pass, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var pass Pass
	if s.owners == nil {
		s.owners = make(map[string]*ownerProgress)
		for _, owner := range s.Config.PreviousCohort {
			s.owners[owner] = &ownerProgress{}
		}
	}
	for owner := range s.owners {
		if slices.Contains(s.Config.Cohort, owner) {
			continue
		}
		if err := s.eraseOwner(ctx, owner); err != nil {
			return pass, err
		}
		delete(s.owners, owner)
		pass.Removed++
	}
	for _, owner := range s.Config.Cohort {
		if err := s.runOwner(ctx, owner, observe, &pass); err != nil {
			return pass, err
		}
	}
	return pass, nil
}

func (s *Service) runOwner(ctx context.Context, owner string, observe bool, pass *Pass) error {
	progress := s.owners[owner]
	if progress == nil {
		progress = &ownerProgress{}
		s.owners[owner] = progress
	}
	deleting, err := s.deleting(ctx, owner)
	if errors.Is(err, queue.ErrErased) {
		return nil
	}
	if err != nil {
		return err
	}
	if deleting {
		if eraseErr := s.eraseOwner(ctx, owner); eraseErr != nil {
			return eraseErr
		}
		delete(s.owners, owner)
		pass.Deleting++
		return nil
	}
	if observe {
		err = s.observeOwner(ctx, owner, progress, pass)
	} else {
		err = s.ingestOwner(ctx, owner, progress, pass)
	}
	if errors.Is(err, queue.ErrErased) {
		return nil
	}
	return err
}

func (s *Service) deleting(ctx context.Context, owner string) (bool, error) {
	var deleting bool
	err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		if err := s.take(1); err != nil {
			return err
		}
		var err error
		deleting, err = s.Python.Deleting(ctx, sc.Admitting(), owner)
		return err
	})
	return deleting, err
}

func (s *Service) eraseOwner(ctx context.Context, owner string) error {
	err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		return s.Sink.EraseOwner(ctx, sc.Admitting(), owner)
	})
	if errors.Is(err, queue.ErrErased) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("erase shadow rows: %w", err)
	}
	// The queue purge runs after the sink scope closes. Shadow tables cascade
	// from queue_tenants, so this removes any writes that won the shared barrier
	// between the sink cleanup and the exclusive queue erase.
	return s.Queue.EraseQueue(ctx, owner)
}

func (s *Service) take(reads int) error {
	if s.Budget == nil || !s.Budget.Take(reads) {
		return ErrBudgetSpent
	}
	return nil
}

func (s *Service) passLimit() int {
	if s.Config.MaxUnitsPerPass <= 0 {
		return maxWalk
	}
	return min(s.Config.MaxUnitsPerPass, 500)
}

func (s *Service) ingestOwner(ctx context.Context, owner string, progress *ownerProgress, pass *Pass) error {
	rescan := !s.Clock.Now().Before(progress.rescanAt)
	cursor, rows, full, err := s.ledgerPage(ctx, owner, &progress.ingest, rescan)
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

func (s *Service) ledgerPage(ctx context.Context, owner string, progress *ledgerProgress, scanLookback bool) (time.Time, []LedgerRow, bool, error) {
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
	if len(jobs) == 0 {
		return nil
	}
	return s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		return s.Sink.RecordPython(ctx, sc.Admitting(), owner, jobs, nil)
	})
}

func (s *Service) lookupJobs(ctx context.Context, owner string, segments []string) ([]PythonJob, error) {
	var jobs []PythonJob
	ids := slices.DeleteFunc(slices.Clone(segments), func(id string) bool { return id == "" })
	for chunk := range slices.Chunk(ids, maxLookup) {
		err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
			if err := s.take(len(chunk)); err != nil {
				return err
			}
			read, err := s.Python.Jobs(ctx, sc.Admitting(), chunk)
			for _, job := range read {
				if observableJob(owner, job) {
					jobs = append(jobs, job)
				}
			}
			return err
		})
		if err != nil {
			return nil, err
		}
	}
	return jobs, nil
}

// A point lookup can also prove a requested job absent, without an owner field.
func observableJob(owner string, job PythonJob) bool {
	return job.OwnerID == owner || !job.Exists && job.OwnerID == "" && job.SegmentID != ""
}

func (s *Service) admit(ctx context.Context, owner string, unit batchunit.Unit) (AdmissionOutcome, error) {
	err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		_, err := sc.Get(ctx, Key(owner, unit.ID))
		return err
	})
	if err == nil {
		return Replayed, nil
	}
	if !errors.Is(err, queue.ErrAbsent) {
		return "", err
	}
	// Admit takes its own tenant scope and reads the account marker once.
	if err := s.take(1); err != nil {
		return "", err
	}
	if _, err := s.Units.Admit(ctx, owner, unit); err != nil {
		return "", err
	}
	return Admitted, nil
}

func (s *Service) recordAdmission(ctx context.Context, owner string, row LedgerRow, unit string, outcome AdmissionOutcome) error {
	return s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		return s.Sink.RecordAdmission(ctx, sc.Admitting(), owner, row, unit, outcome)
	})
}

// observeOwner first walks new results, then refreshes usage for already-admitted segments.
func (s *Service) observeOwner(ctx context.Context, owner string, progress *ownerProgress, pass *Pass) error {
	left := min(s.passLimit(), maxWalk) - pass.Observed
	if left > 0 {
		observed, err := s.walkResults(ctx, owner, progress, left)
		pass.Observed += observed
		if err != nil {
			return err
		}
	}
	_, rows, full, err := s.ledgerPage(ctx, owner, &progress.usage, true)
	if err != nil {
		return err
	}
	for i, row := range rows {
		if err := s.recordUsage(ctx, owner, row); err != nil {
			return err
		}
		if full && endsTimestampGroup(rows, i) {
			progress.usage.after = row.CreatedAt
		}
	}
	if !full {
		progress.usage.after = time.Time{}
	}
	return nil
}

func (s *Service) walkResults(ctx context.Context, owner string, progress *ownerProgress, limit int) (int, error) {
	if progress.walkNext == "" {
		if err := s.startWalk(ctx, owner, progress); err != nil {
			return 0, err
		}
	}
	observed := 0
	for observed < limit && progress.walkNext != "" && progress.walkNext != progress.observed {
		if err := s.observeResult(ctx, owner, progress); err != nil {
			return observed, err
		}
		observed++
	}
	if progress.walkNext == "" || progress.walkNext == progress.observed {
		progress.observed = progress.walkHead
		progress.walkNext = ""
	}
	return observed, nil
}

func (s *Service) startWalk(ctx context.Context, owner string, progress *ownerProgress) error {
	return s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		if err := s.take(1); err != nil {
			return err
		}
		tail, sequence, err := s.Python.OwnerTail(ctx, sc.Admitting(), owner)
		if err != nil {
			return err
		}
		progress.walkHead = tail
		progress.walkNext = tail
		progress.walkSequence = sequence
		return nil
	})
}

func (s *Service) observeResult(ctx context.Context, owner string, progress *ownerProgress) error {
	return s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		if err := s.take(2); err != nil {
			return err
		}
		ids := []string{progress.walkNext}
		results, err := s.Python.Results(ctx, sc.Admitting(), ids)
		if err != nil {
			return err
		}
		if len(results) != 1 || !results[0].Exists || results[0].SegmentID != ids[0] ||
			results[0].LogSequence != progress.walkSequence || results[0].LogSequence <= 0 {
			return errors.New("shadow: result chain unreadable")
		}
		jobs, err := s.Python.Jobs(ctx, sc.Admitting(), ids)
		if err != nil {
			return err
		}
		jobs = slices.DeleteFunc(jobs, func(job PythonJob) bool {
			return !observableJob(owner, job)
		})
		if err := s.Sink.RecordPython(ctx, sc.Admitting(), owner, jobs, results); err != nil {
			return err
		}
		// Python links each committed segment to the prior tail and increments
		// log_sequence in the same transaction (backend/utils/batch_pipeline/merge.py:946-980).
		progress.walkNext = results[0].PreviousSegmentID
		progress.walkSequence--
		return nil
	})
}

func (s *Service) recordUsage(ctx context.Context, owner string, row LedgerRow) error {
	// Projection settles the charge on the same ledger row
	// (backend/database/batch_pipeline_projection.py:1494-1519).
	if row.Protocol != batchProtocol || row.Namespace != s.Config.Namespace || row.UsageCommittedSeconds == nil {
		return nil
	}
	// An empty unit refreshes only the upload's ledger evidence in shadowsink.
	return s.recordAdmission(ctx, owner, row, "", Replayed)
}
