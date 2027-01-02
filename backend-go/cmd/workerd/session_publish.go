package main

import (
	"cmp"
	"context"
	"errors"
	"hash/fnv"
	"hash/maphash"
	"math"
	"slices"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	publicationBatch   = 32
	publicationWorkers = 4
	// Even with both retry lanes full, leave half the pass for ordinary work.
	recoveryBatch    = publicationBatch/2 - publicationWorkers
	publicationRetry = 30 * time.Second
	// Ordinary failures keep their short retry window.
	publicationRetryMax = 15 * time.Minute
	publicationForget   = time.Hour
	sizeRetryMax        = 8 * time.Hour
	heavyInterval       = 10 * time.Second
)

// publicationDelay doubles the wait with each failure in a row. A missing
// conversation is spaced by how long the session has waited instead, which
// survives a restart.
func publicationDelay(err error, waited time.Duration, failures int) time.Duration {
	if errors.Is(err, session.ErrMissingBinding) {
		return min(max(waited, publicationRetry), publicationRetryMax)
	}
	return min(rules.Backoff(publicationRetry, failures), publicationRetryMax)
}

// publicationSpread shortens the longest wait by up to a third, by a different
// share for each session with an ordinary failure.
func publicationSpread(row sessionprivacy.PublicationTarget, delay time.Duration) time.Duration {
	if delay < publicationRetryMax {
		return delay
	}
	h := fnv.New32a()
	_, _ = h.Write([]byte(row.UID + "/" + row.ID))
	return delay - time.Duration(h.Sum32()%uint32(publicationRetryMax/3/time.Second))*time.Second
}

// One publish loop owns the cursors and holds. Losing them can repeat a
// fenced attempt, never acknowledge a revision or change its eligibility.
type publicationSchedule struct {
	spread    maphash.Hash
	nextHeavy time.Time
	cursor    sessionprivacy.PublicationCursor
	after     [2]string
	wait      *prometheus.HistogramVec
	retries   prometheus.Counter
	failures  *prometheus.CounterVec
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

// The hash seed belongs to this replica. Two workers seeing the same backlog
// after a rollout should not repeatedly pick the same sessions together.
func (p *recordPublisher) jitter(row sessionprivacy.PublicationTarget, window time.Duration) time.Duration {
	h := maphash.String(p.spread.Seed(), row.UID+"/"+row.ID)
	return time.Duration(h&math.MaxInt64) % window
}

func (p *recordPublisher) retryDelay(row sessionprivacy.PublicationCandidate, err error, now time.Time, failures int, size bool) time.Duration {
	if size {
		return min(rules.Backoff(time.Hour, failures), sizeRetryMax) + p.jitter(row.PublicationTarget, 15*time.Minute)
	}
	return publicationSpread(row.PublicationTarget, publicationDelay(err, now.Sub(row.Since), failures))
}

func (p *recordPublisher) selectPage(page []sessionprivacy.PublicationCandidate, now time.Time) []sessionprivacy.PublicationCandidate {
	var lanes [2][]sessionprivacy.PublicationCandidate
	var retries []sessionprivacy.PublicationCandidate
	for _, row := range page {
		hold, held := p.hold(row)
		if _, known := p.parked[row.PublicationTarget]; !known && row.Retrying {
			// A restart loses the cause. Pace previously attempted flushes
			// until their first result here, without counting a size failure.
			p.set(row, publicationHold{
				until:    now.Add(p.jitter(row.PublicationTarget, time.Minute)),
				revision: row.Revision, since: row.Since, recovery: true,
			})
			continue
		}
		if held {
			if !now.Before(hold.until) {
				// Keep the original deadline while this session is still being offered.
				hold.seen = now
				p.set(row, hold)
				retries = append(retries, row)
			}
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
	retries = p.retryTurns(retries, now)
	budget := publicationBatch - len(retries)
	var selected []sessionprivacy.PublicationCandidate
	// Alternate to reserve half the shared budget for each class, borrowing
	// any unused turns. The attempt cap includes retries and initializations.
	for len(selected) < budget && len(lanes[0])+len(lanes[1]) > 0 {
		for i, rows := range lanes {
			if len(rows) == 0 || len(selected) == budget {
				continue
			}
			row := rows[0]
			selected = append(selected, row)
			p.after[i] = row.UID
			lanes[i] = rows[1:]
		}
	}
	selected = append(selected, retries...)
	p.observeSelected(selected, now)
	return selected
}

// Serve the longest overdue first within each lane. A previous flush
// start is not evidence of a size rejection after a restart.
func (p *recordPublisher) retryTurns(due []sessionprivacy.PublicationCandidate, now time.Time) []sessionprivacy.PublicationCandidate {
	slices.SortStableFunc(due, func(a, b sessionprivacy.PublicationCandidate) int {
		return p.parked[a.PublicationTarget].until.Compare(p.parked[b.PublicationTarget].until)
	})
	var recovery, retries []sessionprivacy.PublicationCandidate
	for _, row := range due {
		hold := p.parked[row.PublicationTarget]
		if hold.recovery {
			if len(recovery) < recoveryBatch {
				recovery = append(recovery, row)
			}
			continue
		}
		if len(retries) == publicationWorkers {
			continue
		}
		if hold.size {
			if now.Before(p.nextHeavy) {
				continue
			}
			p.nextHeavy = now.Add(heavyInterval)
		}
		retries = append(retries, row)
	}
	return append(recovery, retries...)
}

func (p *recordPublisher) observeSelected(selected []sessionprivacy.PublicationCandidate, now time.Time) {
	if p.wait == nil {
		return
	}
	for _, row := range selected {
		cohort := "catch_up"
		if row.Fresh {
			cohort = "fresh"
		}
		p.wait.WithLabelValues(cohort).Observe(max(0, now.Sub(row.Since).Seconds()))
	}
}

// Walk past attempts (success or failure), held sessions and filtered rows. A
// held one is offered again on a later sweep, by when it is longer overdue.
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
		_, held := p.hold(row)
		if !offered[row.PublicationTarget] && !held {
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
		switch {
		case errors.Is(result, queue.ErrDeferred):
			// Another replica is publishing it. That says nothing about the session.
			continue
		case errors.Is(result, batchconv.ErrRecordRollover):
			s.records.park(targets[i], time.Now())
			s.observeHandoff()
		case errors.Is(result, queue.ErrErased), errors.Is(result, session.ErrAbsent):
			delete(s.records.parked, targets[i].PublicationTarget)
		default:
			s.observeStep("publish", result)
			if result == nil {
				delete(s.records.parked, targets[i].PublicationTarget)
			} else {
				s.records.failed(targets[i], result, time.Now())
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
	// Publish records words_saved only after commit. Its ordinary v3 wake
	// stays on the fast path even when the independent due loop is disabled.
	// A shutdown stops new attempts but lets this one finish. Its four seconds
	// fit in the pod's grace period, and serve waits for it before closing the stores.
	work, cancel := context.WithTimeout(context.WithoutCancel(ctx), 4*time.Second)
	defer cancel()
	return s.gpu.queue.Tenant(work, target.UID, func(scope *queue.Scope) error {
		if err := scope.TrySubject(work, "session.publish", target.ID); err != nil {
			return err
		}
		refused, err := s.privacy.PublicationRefused(work, target.UID, target.ID)
		if err != nil || refused {
			return err
		}
		return s.store.Publish(work, scope.Admitting(), target.ID, now, s.records.writer)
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
