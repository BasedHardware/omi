package main

import (
	"context"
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
	purgeMetrics
}

type purgeMetrics struct {
	age      prometheus.Gauge
	byKind   *prometheus.GaugeVec
	failures *prometheus.CounterVec
}

func newPurgeMetrics(reg *prometheus.Registry) purgeMetrics {
	m := purgeMetrics{
		age: prometheus.NewGauge(prometheus.GaugeOpts{
			Name: "omi_session_privacy_oldest_pending_purge_age_seconds",
			Help: "Age of the oldest pending Go session privacy purge, zero when none is pending.",
		}),
		byKind: prometheus.NewGaugeVec(prometheus.GaugeOpts{
			Name: "omi_session_privacy_pending_age_seconds",
			Help: "Oldest unfinished age by kind, zero when empty.",
		}, []string{"kind"}),
		failures: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_session_privacy_purge_failures_total",
			Help: "Failed purge passes, including age read errors.",
		}, []string{"stage", "cause"}),
	}
	reg.MustRegister(m.age, m.byKind, m.failures)
	return m
}

func (p sessionPurger) pass(ctx context.Context) error {
	pass, cancel := context.WithTimeout(ctx, 45*time.Second)
	defer cancel()
	ages, err := p.store.OldestPendingAges(pass)
	if err != nil {
		p.failures.WithLabelValues("age_read", sessionFailureCause(err)).Inc()
		return err
	}
	p.age.Set(ages.Oldest().Seconds())
	p.byKind.WithLabelValues("account").Set(ages.Account.Seconds())
	p.byKind.WithLabelValues("conversation").Set(ages.Conversation.Seconds())
	p.byKind.WithLabelValues("staging").Set(ages.Staging.Seconds())
	for range 32 {
		worked, err := p.store.Purge(pass, p.objects.RemoveStaged, p.verifyDeleted)
		if err != nil {
			p.failures.WithLabelValues("cleanup", sessionFailureCause(err)).Inc()
			return err
		}
		if !worked {
			return nil
		}
	}
	return nil
}

func (p sessionPurger) verifyDeleted(ctx context.Context, uid, conversation string) (bool, error) {
	ref, err := docstore.Doc("users", uid, "conversations", conversation)
	if err != nil {
		return false, err
	}
	var deleted bool
	err = p.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		return p.docs.Fenced(ctx, scope.Admitting(), uid, func(tx *docstore.Tx) error {
			var data struct {
				Deleted bool `firestore:"deleted"`
			}
			exists, readErr := tx.Get(ref, &data)
			deleted = readErr == nil && (!exists || data.Deleted)
			return readErr
		})
	})
	return deleted, err
}
