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
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	publicationBatch   = 32
	publicationWorkers = 4
	publicationRetry   = 30 * time.Second
	// A conversation that never landed is looked for at most this far apart.
	publicationRetryMax = 15 * time.Minute
)

// publicationDelay spaces attempts on a missing conversation by how long the
// session has waited, so the wait roughly doubles. Other failures retry steadily.
func publicationDelay(err error, waited time.Duration) time.Duration {
	if errors.Is(err, session.ErrMissingBinding) {
		return min(max(waited, publicationRetry), publicationRetryMax)
	}
	return publicationRetry
}

// One publish loop owns the cursors and cooldowns. Losing them can repeat a
// fenced attempt, never acknowledge a revision or change its eligibility.
type publicationSchedule struct {
	cursor   sessionprivacy.PublicationCursor
	after    [2]string
	wait     *prometheus.HistogramVec
	retries  prometheus.Counter
	failures *prometheus.CounterVec
}

func newPublicationSchedule(registry *prometheus.Registry) publicationSchedule {
	p := publicationSchedule{
		wait: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name:    "omi_go_batch_publication_selected_age_seconds",
			Help:    "Age since first dirty result or intake at selection, including retries.",
			Buckets: []float64{1, 10, 30, 60, 120, 300, 900, 3600, 86400},
		}, []string{"cohort"}),
		failures: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_go_batch_publication_failures_total",
			Help: "Failed publication attempts deferred for retry by cause.",
		}, []string{"cause"}),
		retries: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_go_batch_publication_retry_deferred_total",
			Help: "Failed publication attempts deferred until a later pass.",
		}),
	}
	registry.MustRegister(p.wait, p.retries, p.failures)
	return p
}

// Give each visible owner one turn before a second. Within an owner, give
// the key walk precedence so expired cooldowns cannot pin the same prefix.
func ownerTurns(rows []sessionprivacy.PublicationCandidate, after string) []sessionprivacy.PublicationCandidate {
	slices.SortFunc(rows, func(a, b sessionprivacy.PublicationCandidate) int {
		switch {
		case (a.UID > after) != (b.UID > after):
			return cmp.Compare(b.UID, a.UID)
		case a.UID != b.UID:
			return cmp.Compare(a.UID, b.UID)
		case a.Walk != b.Walk:
			if a.Walk {
				return -1
			}
			return 1
		case a.Walk:
			return cmp.Compare(a.ID, b.ID)
		default:
			return cmp.Or(a.Since.Compare(b.Since), cmp.Compare(a.ID, b.ID))
		}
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

// Walk past attempts (success or failure), cooldowns and filtered rows.
// Carry any eligible overflow to the next pass instead of skipping it on
// every sweep when the same 32 hot rows come due between passes.
func (p *recordPublisher) advance(page, selected []sessionprivacy.PublicationCandidate, next sessionprivacy.PublicationCursor) {
	offered := make(map[sessionprivacy.PublicationTarget]bool, len(selected))
	for _, row := range selected {
		offered[row.PublicationTarget] = true
	}
	last := p.cursor.PublicationTarget
	for _, row := range page {
		if !row.Walk {
			continue
		}
		_, parked := p.parked[row.PublicationTarget]
		if !offered[row.PublicationTarget] && !parked {
			next.PublicationTarget = last
			break
		}
		last = row.PublicationTarget
	}
	p.cursor = next
}

func (s *sessionRuntime) publish(ctx context.Context) error {
	now := time.Now()
	s.records.sweep(now)
	page, next, err := s.privacy.PublicationPage(ctx, now, s.records.cursor)
	if err != nil {
		return err
	}
	targets := s.records.selectPage(page, now)
	s.records.advance(page, targets, next)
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
				failed := time.Now()
				s.records.deferUntil(target, failed.Add(publicationDelay(result, failed.Sub(targets[i].Since))))
				if s.records.retries != nil {
					s.records.retries.Inc()
					s.records.failures.WithLabelValues(sessionFailureCause(result)).Inc()
				}
				s.records.logFailure(result)
				passErr = errors.Join(passErr, result)
			}
		}
	}
	return passErr
}

func (s *sessionRuntime) publishOne(ctx context.Context, target sessionprivacy.PublicationTarget, now time.Time) error {
	// A shutdown stops new attempts but lets this one finish. Its four seconds
	// fit in the pod's grace period, and serve waits for it before closing the stores.
	work, cancel := context.WithTimeout(context.WithoutCancel(ctx), 4*time.Second)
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

// logFailure records a failed publication by cause and size only. The error text
// and every identifier stay out of the log.
func (p *recordPublisher) logFailure(err error) {
	if p.logger == nil {
		return
	}
	attrs := []any{"cause", sessionFailureCause(err)}
	if stats, ok := errors.AsType[*sessionstore.FlushError](err); ok {
		attrs = append(attrs, "chunks", stats.Chunks, "result_bytes", stats.ResultBytes, "revision_lag", stats.Lag)
	}
	p.logger.Warn("go_batch_publication_failed", attrs...)
}
