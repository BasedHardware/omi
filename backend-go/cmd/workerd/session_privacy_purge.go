package main

import (
	"context"
	"crypto/rand"
	"errors"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type sessionPurger struct {
	store   sessionprivacy.Store
	objects batchobjects.SessionObjects
	queue   *queue.Store
	docs    *docstore.Store
	gate    func(ctx context.Context, uid string) (held bool, release func(context.Context) error, err error)
	purgeMetrics
}

type purgeMetrics struct {
	age            prometheus.Gauge
	byKind         *prometheus.GaugeVec
	rows           *prometheus.GaugeVec
	waiting        *prometheus.GaugeVec
	failures       *prometheus.CounterVec
	missing        prometheus.Counter
	missingResults prometheus.Gauge
}

func newPurgeMetrics(reg *prometheus.Registry) purgeMetrics {
	m := purgeMetrics{
		age: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "omi_session_privacy_oldest_pending_purge_age_seconds",
			Help: "Age of the oldest late Go session privacy purge. A legal hold or an open account deletion is not late.",
		}),
		byKind: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "omi_session_privacy_pending_age_seconds",
			Help: "Oldest late age by kind, zero when empty.",
		}, []string{"kind"}),
		rows: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "omi_session_privacy_waiting_rows",
			Help: "Unfinished cleanups by kind and by the reason they wait.",
		}, []string{"kind", "reason"}),
		waiting: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "omi_session_privacy_waiting_age_seconds",
			Help: "Oldest unfinished cleanup by kind and by the reason it waits, zero when empty.",
		}, []string{"kind", "reason"}),
		missingResults: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "omi_session_privacy_missing_results_over_week",
			Help: "Chunk rows with results in missing conversation purges enqueued over seven days ago.",
		}),
		missing: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_session_privacy_missing_waits_total",
			Help: "Inferred purges entering a wait for a missing card without deletion evidence.",
		}),
		failures: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_session_privacy_purge_failures_total",
			Help: "Failed cleanup attempts, including age read errors. Legal holds and open account deletions are not failures.",
		}, []string{"stage", "cause"}),
	}
	reg.MustRegister(m.age, m.byKind, m.rows, m.waiting, m.failures, m.missing, m.missingResults)
	return m
}

func (m purgeMetrics) observe(backlog []sessionprivacy.Waiting) {
	ages := sessionprivacy.AgesOf(backlog)
	m.age.Set(ages.Oldest().Seconds())
	m.byKind.WithLabelValues("account").Set(ages.Account.Seconds())
	m.byKind.WithLabelValues("conversation").Set(ages.Conversation.Seconds())
	m.byKind.WithLabelValues("staging").Set(ages.Staging.Seconds())
	m.byKind.WithLabelValues("text").Set(ages.Text.Seconds())
	for _, kind := range []string{"account", "conversation", "staging", "text", "upload_part"} {
		for _, reason := range sessionprivacy.WaitReasons() {
			m.rows.WithLabelValues(kind, string(reason)).Set(0)
			m.waiting.WithLabelValues(kind, string(reason)).Set(0)
		}
	}
	var missingResults int64
	for _, group := range backlog {
		missingResults += group.MissingResults
		m.rows.WithLabelValues(group.Kind, string(group.Reason)).Set(float64(group.Rows))
		m.waiting.WithLabelValues(group.Kind, string(group.Reason)).Set(group.Oldest.Seconds())
	}
	m.missingResults.Set(float64(missingResults))
}

// A failed gauge read does not stop the cleanup, and a failed row does not stop the rows after it.
func (p sessionPurger) pass(ctx context.Context) error {
	pass, cancel := context.WithTimeout(ctx, 150*time.Second)
	defer cancel()
	backlog, err := p.store.Backlog(pass)
	if err != nil {
		p.failures.WithLabelValues("age_read", sessionFailureCause(err)).Inc()
	} else {
		p.observe(backlog)
	}
	return errors.Join(err, p.store.PurgeDue(pass, p.eraser()))
}

func (p sessionPurger) eraser() sessionprivacy.Eraser {
	return sessionprivacy.Eraser{
		Begin:   p.gate,
		Verify:  p.verify,
		Remove:  p.remove,
		Expired: p.objects.StagingExpired,
		Missing: func() { p.missing.Inc() },
		Failed: func(err error) {
			p.failures.WithLabelValues("cleanup", sessionFailureCause(err)).Inc()
		},
	}
}

func (p sessionPurger) remove(ctx context.Context, uid, chunk string) error {
	gone, err := p.objects.RemoveStaged(ctx, uid, chunk, func() bool { return sessionprivacy.SliceSpent(ctx) })
	if err == nil && !gone {
		return sessionprivacy.ErrMore
	}
	return err
}

// eraseGate reads the hold authority Python uses and keeps a new hold out until release or expiry.
func eraseGate(docs *docstore.Store) func(context.Context, string) (bool, func(context.Context) error, error) {
	return func(ctx context.Context, uid string) (bool, func(context.Context) error, error) {
		ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
		defer cancel()
		token := rand.Text()
		held, err := docs.AcquireEraseGate(ctx, uid, token, time.Now())
		return held, func(ctx context.Context) error { return docs.ReleaseEraseGate(ctx, uid, token) }, err
	}
}

// verify checks an inferred purge. A merged conversation counts as deleted only when its survivor is.
func (p sessionPurger) verify(ctx context.Context, uid, id string) (sessionprivacy.Verdict, error) {
	var deleted, missing bool
	err := p.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		return p.docs.Fenced(ctx, scope.Admitting(), uid, func(tx *docstore.Tx) (err error) {
			deleted, missing, err = tx.VerifyConversationDeletion(uid, id)
			return err
		})
	})
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return sessionprivacy.VerdictOwnerDeleting, nil
	case errors.Is(err, queue.ErrErased):
		// The account wipe has already erased this owner. Finish what remains.
		return sessionprivacy.VerdictDeleted, nil
	case err != nil:
		return sessionprivacy.VerdictUnknown, err
	case missing:
		return sessionprivacy.VerdictMissing, nil
	case deleted:
		return sessionprivacy.VerdictDeleted, nil
	}
	return sessionprivacy.VerdictLive, nil
}
