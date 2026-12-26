package main

import (
	"log/slog"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"sync/atomic"

	"github.com/prometheus/client_golang/prometheus"
)

const (
	network = `(wifi|cellular|other|none|unknown)`
	age     = `(unknown|[0-9]{1,7})`
)

var reconnectPattern = regexp.MustCompile(`^v=1;c=(peer|busy|error|local|bluetooth|user);q=` + age + `;a=` + age +
	`;i=` + network + `>` + network + `;h=` + age + `;b=(0|1|unknown);n=([0-9]{1,3});w=([0-9]{1,7});k=([0-9]{1,7});d=([0-9]{1,7})$`)

type reconnectReport struct {
	cause, serverAge, audioAge, opened, closed, changeAge, background string
	failures, wait, setup, failedDial                                 int
}

func parseReconnect(headers http.Header) *reconnectReport {
	values := headers.Values("X-Omi-Reconnect")
	if len(values) != 1 || len(values[0]) > 128 {
		return nil
	}
	m := reconnectPattern.FindStringSubmatch(values[0])
	if m == nil {
		return nil
	}
	for _, v := range []string{m[2], m[3], m[6], m[9], m[10], m[11]} {
		// The pattern already limits numeric values to seven decimal digits.
		if len(v) == 7 && v != "unknown" && v > "3600000" {
			return nil
		}
	}
	var counts [4]int
	for i, v := range m[8:12] {
		n, err := strconv.Atoi(v)
		if err != nil {
			return nil
		}
		counts[i] = n
	}
	failures, wait, setup, dial := counts[0], counts[1], counts[2], counts[3]
	if dial > wait || (failures == 0 && dial != 0) {
		return nil
	}
	return &reconnectReport{m[1], m[2], m[3], m[4], m[5], m[6], m[7], failures, wait, setup, dial}
}

type reconnectMetrics struct {
	gap      *prometheus.HistogramVec
	failures *prometheus.CounterVec
	reports  atomic.Uint64
}

func newReconnectMetrics(reg *prometheus.Registry) *reconnectMetrics {
	labels := []string{"os", "cause"}
	m := &reconnectMetrics{
		gap:      prometheus.NewHistogramVec(prometheus.HistogramOpts{Name: "omi_listend_reconnect_seconds", Help: "Client close to dial start on accepted reconnects.", Buckets: []float64{1, 5, 15, 30, 60, 120}}, labels),
		failures: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_listend_reconnect_failed_tries_total", Help: "Failed attempts before an accepted reconnect."}, labels),
	}
	reg.MustRegister(m.gap, m.failures)
	return m
}

// Observe only after upgrade. Neither admission nor audio depends on this header.
func (s *server) observeReconnect(headers http.Header) {
	m := s.reconnect
	os := strings.ToLower(headers.Get("X-App-Platform"))
	if m == nil || (os != "ios" && os != "android") {
		return
	}
	r := parseReconnect(headers)
	if r == nil {
		return
	}
	m.gap.WithLabelValues(os, r.cause).Observe(float64(r.wait+r.setup) / 1000)
	m.failures.WithLabelValues(os, r.cause).Add(float64(r.failures))
	if m.reports.Add(1)%100 == 0 {
		slog.Info("listen_reconnect", "os", os, "cause", r.cause, "server_age_ms", r.serverAge, "audio_age_ms", r.audioAge,
			"open_interface", r.opened, "close_interface", r.closed, "change_age_ms", r.changeAge, "background", r.background,
			"failures", r.failures, "wait_ms", r.wait, "setup_ms", r.setup, "failed_dial_ms", r.failedDial)
	}
}
