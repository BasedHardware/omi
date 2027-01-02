package main

import (
	"context"
	"net/http"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
)

const (
	callFirestore = "firestore_read"
	callPostgres  = "postgres"
)

type metrics struct {
	registry      *prometheus.Registry
	external      *prometheus.CounterVec
	firestore     *prometheus.CounterVec
	budgetStopped prometheus.Counter
	budgetReads   prometheus.Counter
}

func newMetrics() *metrics {
	m := &metrics{
		registry: prometheus.NewRegistry(),
		external: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_batch_shadow_external_calls_total",
			Help: "External operations by destination.",
		}, []string{"kind"}),
		firestore: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_batch_shadow_firestore_calls_total",
			Help: "Firestore calls attempted by the read-only Reader.",
		}, []string{"caller"}),
		budgetReads: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_batch_shadow_firestore_budget_reads_total",
			Help: "Document read units charged to the Firestore budget.",
		}),
		budgetStopped: prometheus.NewCounter(prometheus.CounterOpts{
			Name: "omi_batch_shadow_budget_stopped_total",
			Help: "Passes or reads stopped by the Firestore read cap.",
		}),
	}
	m.registry.MustRegister(m.external, m.firestore, m.budgetStopped, m.budgetReads)
	m.external.WithLabelValues(callFirestore)
	m.external.WithLabelValues(callPostgres)
	return m
}

// firestoreCall is the Reader's hook. Caller names are fixed at the call sites,
// with no owner or document path in a label.
func (m *metrics) firestoreCall(caller string) {
	m.external.WithLabelValues(callFirestore).Inc()
	m.firestore.WithLabelValues(caller).Inc()
}

func (m *metrics) postgresCall() {
	m.external.WithLabelValues(callPostgres).Inc()
}

func (m *metrics) handler() http.Handler {
	mux := http.NewServeMux()
	mux.Handle("GET /metrics", promhttp.HandlerFor(m.registry, promhttp.HandlerOpts{}))
	return mux
}

func (m *metrics) TraceQueryStart(ctx context.Context, _ *pgx.Conn, _ pgx.TraceQueryStartData) context.Context {
	m.postgresCall()
	return ctx
}

func (*metrics) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}
