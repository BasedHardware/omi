package main

import (
	"cmp"
	"context"
	"errors"
	"slices"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	publicationBatch   = 32
	publicationWorkers = 4
	publicationRetry   = 30 * time.Second
)

// One publish loop owns the cursors and cooldowns. Losing them can repeat a
// fenced attempt, never acknowledge a revision or change its eligibility.
type publicationSchedule struct {
	cursor  sessionprivacy.PublicationTarget
	after   [2]string
	wait    *prometheus.HistogramVec
	retries prometheus.Counter
}

func newPublicationSchedule(registry *prometheus.Registry) publicationSchedule {
	p := publicationSchedule{
		wait: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name:    "omi_go_batch_publication_selected_age_seconds",
			Help:    "Age since first dirty result or intake at selection, including retries.",
			Buckets: []float64{1, 10, 30, 60, 120, 300, 900, 3600, 86400},
		}, []string{"cohort"}),
		retries: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_go_batch_publication_retry_deferred_total",
			Help: "Failed publication attempts deferred until a later pass.",
		}),
	}
	registry.MustRegister(p.wait, p.retries)
	return p
}

// Each owner gets one turn before a second one. Resume after the previous
// winner, ordering that owner's sessions by the oldest outstanding work.
func ownerTurns(rows []sessionprivacy.PublicationCandidate, after string) []sessionprivacy.PublicationCandidate {
	slices.SortFunc(rows, func(a, b sessionprivacy.PublicationCandidate) int {
		if (a.UID > after) != (b.UID > after) {
			return cmp.Compare(b.UID, a.UID)
		}
		return cmp.Or(cmp.Compare(a.UID, b.UID), a.Since.Compare(b.Since), cmp.Compare(a.ID, b.ID))
	})
	var rounds [][]sessionprivacy.PublicationCandidate
	n := 0
	for i, row := range rows {
		if i == 0 || rows[i-1].UID != row.UID {
			n = 0
		}
		if len(rounds) == n {
			rounds = append(rounds, nil)
		}
		rounds[n] = append(rounds[n], row)
		n++
	}
	return slices.Concat(rounds...)
}

func (p *recordPublisher) selectPage(page []sessionprivacy.PublicationCandidate, now time.Time) []sessionprivacy.PublicationCandidate {
	var lanes [2][]sessionprivacy.PublicationCandidate
	for _, row := range page {
		if _, parked := p.parked[row.PublicationTarget]; parked {
			continue
		}
		lane := 1
		if row.Fresh {
			lane = 0
		}
		lanes[lane] = append(lanes[lane], row)
	}
	for i := range lanes {
		lanes[i] = ownerTurns(lanes[i], p.after[i])
	}
	var selected []sessionprivacy.PublicationCandidate
	// Alternate to reserve half the shared budget for each class, borrowing
	// any unused turns. The attempt cap includes retries and initializations.
	for len(selected) < publicationBatch && len(lanes[0])+len(lanes[1]) > 0 {
		for i, rows := range lanes {
			if len(rows) == 0 || len(selected) == publicationBatch {
				continue
			}
			row := rows[0]
			selected = append(selected, row)
			p.after[i] = row.UID
			lanes[i] = rows[1:]
			if p.wait != nil {
				p.wait.WithLabelValues([2]string{"fresh", "catch_up"}[i]).Observe(max(0, now.Sub(row.Since).Seconds()))
			}
		}
	}
	return selected
}

func (s *sessionRuntime) publish(ctx context.Context) error {
	now := time.Now()
	s.records.sweep(now)
	page, next, err := s.privacy.PublicationPage(ctx, now, s.records.cursor)
	if err != nil {
		return err
	}
	s.records.cursor = next
	targets := s.records.selectPage(page, now)
	// Every selected (owner, session) is distinct. Tenant and Subject still
	// serialize a session against erasure and attempts from another replica.
	var group sync.WaitGroup
	results := make([]error, len(targets))
	for worker := range min(publicationWorkers, len(targets)) {
		group.Go(func() {
			for i := worker; i < len(targets) && ctx.Err() == nil; i += publicationWorkers {
				results[i] = s.publishOne(ctx, targets[i].PublicationTarget, now)
			}
		})
	}
	group.Wait()
	if err := ctx.Err(); err != nil {
		return err
	}
	var passErr error
	for i, result := range results {
		target := targets[i].PublicationTarget
		switch {
		case errors.Is(result, batchconv.ErrRecordRollover):
			s.records.park(target, time.Now())
			s.observeHandoff()
		case errors.Is(result, queue.ErrErased), errors.Is(result, session.ErrAbsent):
			continue
		default:
			s.observeStep("publish", result)
			if result != nil {
				s.records.deferUntil(target, time.Now().Add(publicationRetry))
				if s.records.retries != nil {
					s.records.retries.Inc()
				}
				passErr = errors.Join(passErr, result)
			}
		}
	}
	return passErr
}

func (s *sessionRuntime) publishOne(ctx context.Context, target sessionprivacy.PublicationTarget, now time.Time) error {
	work, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	return s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
		return scope.Subject(work, "session.publish", target.ID, func() error {
			refused, err := s.privacy.PublicationRefused(work, target.UID, target.ID)
			if err != nil || refused {
				return err
			}
			return s.store.Publish(work, scope.Admitting(), target.ID, now, s.records.writer)
		})
	})
}
