package main

import (
	"context"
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
	held    func(ctx context.Context, uid string) (bool, error)
	purgeMetrics
}

type purgeMetrics struct {
	age      prometheus.Gauge
	byKind   *prometheus.GaugeVec
	rows     *prometheus.GaugeVec
	waiting  *prometheus.GaugeVec
	failures *prometheus.CounterVec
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
		failures: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_session_privacy_purge_failures_total",
			Help: "Failed cleanup attempts, including age read errors. Legal holds and open account deletions are not failures.",
		}, []string{"stage", "cause"}),
	}
	reg.MustRegister(m.age, m.byKind, m.rows, m.waiting, m.failures)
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
	for _, group := range backlog {
		m.rows.WithLabelValues(group.Kind, string(group.Reason)).Set(float64(group.Rows))
		m.waiting.WithLabelValues(group.Kind, string(group.Reason)).Set(group.Oldest.Seconds())
	}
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
		Held:   p.held,
		Verify: p.verify,
		Remove: p.objects.RemoveStaged,
		Failed: func(err error) {
			p.failures.WithLabelValues("cleanup", sessionFailureCause(err)).Inc()
		},
	}
}

// legalHold reads the authority Python uses. Only a well-formed hold answers; anything else is an
// error, so the cleanup waits. The read is not fenced: a hold must be visible while the owner's
// account is being deleted.
func legalHold(docs *docstore.Store) func(context.Context, string) (bool, error) {
	return func(ctx context.Context, uid string) (bool, error) {
		ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
		defer cancel()
		hold, found, err := docs.ReadSupportRecord(ctx, "legal_holds", uid)
		if err != nil {
			return false, err
		}
		if !found || (docstore.DeletionState{Hold: hold}).HoldClear() {
			return false, nil
		}
		released := map[string]any{"active": false, "schema_version": hold["schema_version"], "issuer": hold["issuer"]}
		if hold["active"] == true && (docstore.DeletionState{Hold: released}).HoldClear() {
			return true, nil
		}
		return false, errors.New("invalid legal hold")
	}
}

// verify reads the document behind an inferred purge.
func (p sessionPurger) verify(ctx context.Context, uid, id string) (sessionprivacy.Verdict, error) {
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if err != nil {
		return sessionprivacy.VerdictUnknown, err
	}
	var data struct {
		Deleted bool `firestore:"deleted"`
	}
	var exists bool
	err = p.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		return p.docs.Fenced(ctx, scope.Admitting(), uid, func(tx *docstore.Tx) error {
			var readErr error
			exists, readErr = tx.Get(ref, &data)
			return readErr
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
	case !exists || data.Deleted:
		return sessionprivacy.VerdictDeleted, nil
	}
	return sessionprivacy.VerdictLive, nil
}
