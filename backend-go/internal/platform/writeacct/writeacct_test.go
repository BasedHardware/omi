package writeacct_test

import (
	"errors"
	"fmt"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

const route = "PATCH /v1/users/onboarding"

func meter(t *testing.T) (*writeacct.Meter, *prometheus.Registry) {
	t.Helper()
	reg := prometheus.NewRegistry()
	m, err := writeacct.New(reg, map[string][]writeacct.Effect{route: {writeacct.Onboarding, writeacct.ActivityUser}})
	if err != nil {
		t.Fatal(err)
	}
	return m, reg
}

// series returns each value of family whose labels include want.
func series(t *testing.T, reg *prometheus.Registry, family string, want map[string]string) []float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var values []float64
	for _, f := range families {
		if f.GetName() != family {
			continue
		}
	metrics:
		for _, m := range f.GetMetric() {
			labels := map[string]string{}
			for _, l := range m.GetLabel() {
				labels[l.GetName()] = l.GetValue()
			}
			for k, v := range want {
				if labels[k] != v {
					continue metrics
				}
			}
			values = append(values, m.GetCounter().GetValue())
		}
	}
	return values
}

func writes(t *testing.T, reg *prometheus.Registry, e writeacct.Effect, o writeacct.Outcome) float64 {
	t.Helper()
	v := series(t, reg, "omi_apid_write_total", map[string]string{"route": route, "store": e.Store(), "effect": string(e), "outcome": string(o)})
	if len(v) != 1 {
		return -1
	}
	return v[0]
}

func TestEverySeriesStartsAtZero(t *testing.T) {
	_, reg := meter(t)
	for _, e := range []writeacct.Effect{writeacct.Onboarding, writeacct.ActivityUser} {
		for _, o := range writeacct.Outcomes() {
			if got := writes(t, reg, e, o); got != 0 {
				t.Errorf("%s %s = %v", e, o, got)
			}
		}
	}
	if n := len(series(t, reg, "omi_apid_write_total", nil)); n != 2*len(writeacct.Outcomes()) {
		t.Fatalf("%d write series", n)
	}
	if v := series(t, reg, "omi_apid_write_failed_requests_total", map[string]string{"route": route}); len(v) != 1 || v[0] != 0 {
		t.Fatalf("failed-request series %v", v)
	}
	if _, err := writeacct.New(prometheus.NewRegistry(), map[string][]writeacct.Effect{route: nil}); err == nil {
		t.Fatal("accepted a route without a primary effect")
	}
}

func TestResult(t *testing.T) {
	wrapped := fmt.Errorf("commit: %w", docstore.ErrOwnerDeleting)
	for err, want := range map[error]writeacct.Outcome{nil: writeacct.Committed, wrapped: writeacct.Fenced, errors.New("unavailable"): writeacct.Error} {
		if got := writeacct.Result(err); got != want {
			t.Errorf("%v: %s, want %s", err, got, want)
		}
	}
}

// Each outcome a store records is counted under the request's route.
func TestRecordEachOutcome(t *testing.T) {
	m, reg := meter(t)
	for _, o := range writeacct.Outcomes() {
		ctx, done := m.Scope(t.Context(), "PATCH", "/v1/users/onboarding")
		writeacct.Record(ctx, writeacct.Onboarding, o)
		done(200)
		if got := writes(t, reg, writeacct.Onboarding, o); got != 1 {
			t.Errorf("%s counted %v", o, got)
		}
	}
	// Outside a counted request, and on an unlisted route, nothing is counted.
	writeacct.Record(t.Context(), writeacct.Onboarding, writeacct.Committed)
	ctx, done := m.Scope(t.Context(), "GET", "/v1/users/onboarding")
	writeacct.Record(ctx, writeacct.Onboarding, writeacct.Committed)
	done(200)
	if got := writes(t, reg, writeacct.Onboarding, writeacct.Committed); got != 1 {
		t.Fatalf("committed counted %v", got)
	}
}

// A request answered below 500 after write errors counts once as failed; a 5xx is left to
// the load balancer; a 4xx before any write counts the primary effect refused or fenced.
func TestRequestOutcomes(t *testing.T) {
	m, reg := meter(t)
	failed := func() float64 {
		return series(t, reg, "omi_apid_write_failed_requests_total", map[string]string{"route": route})[0]
	}
	run := func(status int, records ...writeacct.Outcome) {
		ctx, done := m.Scope(t.Context(), "PATCH", "/v1/users/onboarding")
		for _, o := range records {
			writeacct.Record(ctx, writeacct.ActivityUser, o)
		}
		done(status)
	}
	run(200, writeacct.Error, writeacct.Error)
	if failed() != 1 {
		t.Fatalf("two errors in one request counted %v times", failed())
	}
	run(500, writeacct.Error)
	run(200, writeacct.Committed)
	if failed() != 1 {
		t.Fatalf("failed requests %v", failed())
	}
	run(422)
	run(429)
	run(403)
	run(403, writeacct.Fenced)
	run(404, writeacct.Committed)
	run(503)
	if r, f := writes(t, reg, writeacct.Onboarding, writeacct.Refused), writes(t, reg, writeacct.Onboarding, writeacct.Fenced); r != 2 || f != 1 {
		t.Fatalf("refused %v fenced %v", r, f)
	}
}
