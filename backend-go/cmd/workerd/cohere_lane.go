package main

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// cohereFlag is the lane's ramp and its kill switch (SCA-11819). A missing or inactive rule admits
// nobody and sends queued chunks to their vendor. An active rule at 0% stops admission only.
const cohereFlag = "batch_cohere_lane"

const (
	cohereStateFresh = 5 * time.Second
	cohereErrorGrace = 15 * time.Second
	coherePullEvery  = 10 * time.Second
	cohereReadLimit  = 1 * time.Second
)

// cohereLane moves vendor audio in the languages the Cohere GPU pool serves to that pool, and back to
// the vendor Python chose when the pool cannot take it. A nil lane changes nothing.
type cohereLane struct {
	store     *sessionstore.Store
	flags     flagSnapshot
	logger    *slog.Logger
	decisions *prometheus.CounterVec

	mu       sync.Mutex
	state    string
	readAt   time.Time
	goodAt   time.Time
	pulledAt time.Time
}

func openCohereLane(ctx context.Context, store *sessionstore.Store, registry *prometheus.Registry, logger *slog.Logger) *cohereLane {
	if !store.CohereInstalled(ctx) {
		return nil
	}
	decisions := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_cohere_decisions_total",
		Help: "Vendor chunks with speech in a language the Cohere GPU pool serves, by admission decision. Only cohere enters the pool.",
	}, []string{"decision"})
	for _, decision := range []string{"cohere", "flag", "unhealthy", "breaker", "backlog", "error"} {
		decisions.WithLabelValues(decision)
	}
	registry.MustRegister(decisions)
	store.RegisterCohere(registry)
	return &cohereLane{store: store, logger: logger, decisions: decisions}
}

// follow sets the flag source before the runtime serves. Without one the lane stays off.
func (l *cohereLane) follow(flags flagSnapshot) {
	if l != nil {
		l.flags = flags
	}
}

// choose returns the route for a vendor chunk whose speech the caller has already measured.
func (l *cohereLane) choose(ctx context.Context, uid string, vendor session.Route, meta *session.Metadata) session.Route {
	if l == nil || !rules.CohereServes(meta.Language) {
		return vendor
	}
	decision := l.decide(ctx, uid)
	l.decisions.WithLabelValues(decision).Inc()
	if decision != "cohere" {
		return vendor
	}
	meta.CohereFallback = vendor
	return session.Cohere
}

func (l *cohereLane) decide(ctx context.Context, uid string) string {
	ctx, cancel := context.WithTimeout(ctx, cohereReadLimit)
	defer cancel()
	if l.flags == nil || !syncreceipts.FlagEnabled(l.flags(ctx), uid, cohereFlag) {
		return "flag"
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	now := time.Now()
	if now.Sub(l.readAt) >= cohereStateFresh {
		state, err := l.store.CohereState(ctx)
		if err != nil {
			l.logger.WarnContext(ctx, "go_batch_cohere_lane", "operation", "state", "err", err)
			// Keep the last known-good state across brief DB jitter instead of blackholing
			// five seconds of admissions to vendors on a single transient timeout.
			if !l.readAt.IsZero() && l.state != "" && l.state != "error" && now.Sub(l.goodAt) < cohereErrorGrace {
				l.readAt = now
			} else {
				l.state, l.readAt = "error", now
			}
		} else {
			l.state, l.readAt, l.goodAt = state, now, now
		}
	}
	if l.state == "open" {
		return "cohere"
	}
	return l.state
}

// pulled records a worker's pull, at most every coherePullEvery: a waiting pull polls many times a second.
func (l *cohereLane) pulled(ctx context.Context) error {
	l.mu.Lock()
	due := time.Since(l.pulledAt) >= coherePullEvery
	if due {
		l.pulledAt = time.Now()
	}
	l.mu.Unlock()
	if !due {
		return nil
	}
	return l.store.CoherePulled(ctx)
}

func (l *cohereLane) served(ctx context.Context, chunk session.Chunk) {
	if l == nil || chunk.Route != session.Cohere {
		return
	}
	if err := l.store.CohereServed(ctx, chunk.CaptureEnd-chunk.CaptureStart); err != nil {
		l.logger.WarnContext(ctx, "go_batch_cohere_lane", "operation", "served")
	}
}

// sweep runs on every replica. A flag store that has not answered yet is not an order to empty the lane.
func (l *cohereLane) sweep(ctx context.Context) error {
	if l == nil {
		return nil
	}
	return l.store.SweepCohere(ctx, l.off(ctx))
}

func (l *cohereLane) off(ctx context.Context) bool {
	if l.flags == nil {
		return true
	}
	snapshot := l.flags(ctx)
	if !snapshot.Loaded {
		return false
	}
	for _, rule := range snapshot.Rules {
		if rule.Key == cohereFlag {
			return !rule.Active
		}
	}
	return true
}

// claimCompute keeps the two worker kinds apart: a claim reads one route only.
func (s sessionGPU) claimCompute(ctx context.Context, request batch.PullRequest) ([]sessionstore.Lease, error) {
	seconds := request.MaxItemSeconds + 0.5/16000
	if request.Route != rules.Cohere {
		return s.store.ClaimGPU(ctx, request.Limit, request.BackfillSlots, seconds, s.lease, s.attemptCap())
	}
	if s.cohere == nil {
		return nil, nil
	}
	if err := s.cohere.pulled(ctx); err != nil {
		return nil, err
	}
	return s.store.ClaimCohere(ctx, request.Limit, request.BackfillSlots, seconds, s.lease)
}

// leaveCohere gives a Cohere chunk to the vendor Python chose. False means it is Parakeet work.
func (s sessionGPU) leaveCohere(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, reason sessionstore.CohereFallback, receipt *batch.SettlementReceipt) (bool, error) {
	if s.cohere == nil {
		return false, nil
	}
	moved, err := s.store.FallbackCohere(ctx, a, key, token, reason)
	if moved {
		receipt.Changed, receipt.Disposition = true, rules.ComputeRetry
	}
	return moved, err
}

// emptyCohere sends audio the model found no words in to its vendor: Python measured speech there before it
// chose one. The receipt stays replay_same, because the worker accepts no retry as the answer to a result.
func (s sessionGPU) emptyCohere(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, ref session.ObjectRef) error {
	moved, err := s.leaveCohere(ctx, a, key, token, sessionstore.CohereEmpty, new(batch.SettlementReceipt))
	if err != nil {
		return err
	}
	if !moved {
		return session.ErrLease
	}
	s.reportCleanup(s.objects.DeleteResult(ctx, a, key, ref))
	return nil
}

// vendorChunk requires the edge's speech measurement and lets the Cohere lane take an upload that has speech.
func (s sessionHTTP) vendorChunk(ctx context.Context, uid string, kind session.Kind, c *sessionAudioWire, duration float64) (silent, measured bool) {
	speech, err := session.SpeechLength(c.Meta.VendorSpans, duration)
	if err != nil || !c.Meta.VendorSkip && speech <= 0 {
		return false, false
	}
	if kind == session.ExternalUpload && !c.Meta.VendorSkip {
		c.Route = s.cohere.choose(ctx, uid, c.Route, &c.Meta)
	}
	return c.Meta.VendorSkip, true
}
