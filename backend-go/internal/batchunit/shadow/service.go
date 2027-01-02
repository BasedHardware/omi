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

var errOwnerDeleting = errors.New("shadow: owner is deleting")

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
	ingest, usage                     ledgerProgress
	rescanAt, usageRescanAt           time.Time
	ingestStarted, ingestOverlapFloor time.Time
	observed                          string
	walkHead, walkNext                string
	walkSequence                      int64
}

type ledgerProgress struct {
	// after is the last row handled, or the zero cursor between walks.
	after LedgerCursor
	limit int
}

type passMode int

const (
	ingestPass passMode = iota
	observePass
	pollPass
)

// Poll ingests and observes each owner under one initial deletion check.
func (s *Service) Poll(ctx context.Context) (Pass, error) {
	return s.runPass(ctx, pollPass)
}

// IngestPass reads committed ledger rows and admits their units.
func (s *Service) IngestPass(ctx context.Context) (Pass, error) {
	return s.runPass(ctx, ingestPass)
}

// ObservePass follows the result chain and reads current usage from the ledger.
func (s *Service) ObservePass(ctx context.Context) (Pass, error) {
	return s.runPass(ctx, observePass)
}

func (s *Service) runPass(ctx context.Context, mode passMode) (Pass, error) {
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
	var pollErr error
	for _, owner := range s.Config.Cohort {
		if err := s.runOwner(ctx, owner, mode, &pass); err != nil {
			if mode != pollPass || errors.Is(err, ErrBudgetSpent) || ctx.Err() != nil {
				return pass, errors.Join(pollErr, err)
			}
			pollErr = errors.Join(pollErr, err)
		}
	}
	return pass, pollErr
}

func (s *Service) runOwner(ctx context.Context, owner string, mode passMode, pass *Pass) error {
	progress := s.owners[owner]
	if progress == nil {
		progress = &ownerProgress{}
		s.owners[owner] = progress
	}
	err := s.Queue.Tenant(ctx, owner, func(sc *queue.Scope) error {
		return s.checkDeletion(ctx, sc.Admitting(), owner)
	})
	if err == nil && mode != observePass {
		err = s.ingestOwner(ctx, owner, progress, pass)
	}
	if err == nil && mode != ingestPass {
		err = s.observeOwner(ctx, owner, progress, pass)
	}
	if errors.Is(err, errOwnerDeleting) {
		if eraseErr := s.eraseOwner(ctx, owner); eraseErr != nil {
			return eraseErr
		}
		pass.Deleting++
	}
	if errors.Is(err, errOwnerDeleting) || errors.Is(err, queue.ErrErased) {
		delete(s.owners, owner)
		return nil
	}
	return err
}

func (s *Service) checkDeletion(ctx context.Context, a queue.Admitting, owner string) error {
	if err := s.take(1); err != nil {
		return err
	}
	deleting, err := s.Python.Deleting(ctx, a, owner)
	if err != nil {
		return err
	}
	if deleting {
		return errOwnerDeleting
	}
	return nil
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
	return s.observeUsage(ctx, owner, progress)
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
		if err := s.checkDeletion(ctx, sc.Admitting(), owner); err != nil {
			return err
		}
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
