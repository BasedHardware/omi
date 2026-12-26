package main

import "github.com/prometheus/client_golang/prometheus"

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
