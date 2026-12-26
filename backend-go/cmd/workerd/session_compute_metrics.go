package main

import "github.com/prometheus/client_golang/prometheus"

func newServerTextMetrics(registry *prometheus.Registry) func(string, string) {
	checks := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_session_server_text_checks_total",
		Help: "Checks before sound reaches a recogniser whether its owner allows server text, by recogniser and outcome."}, []string{"recogniser", "outcome"})
	for _, recogniser := range []string{"gpu", "vendor"} {
		for _, outcome := range []string{"allow", "off", "unavailable"} {
			checks.WithLabelValues(recogniser, outcome)
		}
	}
	registry.MustRegister(checks)
	return func(recogniser, outcome string) { checks.WithLabelValues(recogniser, outcome).Inc() }
}

func newEmptyRetries(registry *prometheus.Registry) *prometheus.CounterVec {
	c := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_go_batch_native_empty_retries_total",
		Help: "Committed wordless native recording parts withheld after GPU retries. Positive means an earlier failed attempt on the same copy reported speech. Unknown includes unmeasured attempts and true silence.",
	}, []string{"route", "prior"})
	for _, prior := range []string{"positive", "unknown"} {
		c.WithLabelValues("gpu", prior)
	}
	registry.MustRegister(c)
	return c
}
