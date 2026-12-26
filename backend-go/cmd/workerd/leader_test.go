package main

import (
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func TestLeaderIsExclusiveAndFailsOver(t *testing.T) {
	_, _, pool, _ := openSessionHTTPTestStores(t)
	dsn := pool.Config().ConnString()
	a, b := &leader{dsn: dsn}, &leader{dsn: dsn}
	if !a.Acquire(t.Context()) || b.Acquire(t.Context()) {
		t.Fatal("exactly one replica must lead")
	}
	if !a.Acquire(t.Context()) || !a.Leading() || b.Leading() {
		t.Fatal("the leader must keep leading across passes")
	}
	a.Close(t.Context())
	if a.Leading() || !b.Acquire(t.Context()) || !b.Leading() {
		t.Fatal("leadership must pass on when the leader's connection ends")
	}
	b.Close(t.Context())
}

func TestAgeSamplesComeFromTheLeaderOnly(t *testing.T) {
	store, _, pool, _ := openSessionHTTPTestStores(t)
	dsn := pool.Config().ConnString()
	holder, follower := &leader{dsn: dsn}, &leader{dsn: dsn}
	t.Cleanup(func() { holder.Close(t.Context()); follower.Close(t.Context()) })
	now := time.Date(2026, 12, 22, 22, 0, 0, 0, time.UTC)
	lead, other := newAgeCollector(store, holder, 3), newAgeCollector(store, follower, 3)
	lead.now, other.now = func() time.Time { return now }, func() time.Time { return now }
	for _, c := range []*ageCollector{lead, other} {
		if err := c.refresh(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	reg := prometheus.NewRegistry()
	reg.MustRegister(lead)
	body := scrape(t, metricsHandler(reg))
	for _, stage := range []string{"unpublished_session", "ready_chunk", "held_chunk"} {
		if !strings.Contains(body, `omi_go_batch_oldest_age_seconds{stage="`+stage+`"} 0`) {
			t.Fatalf("leader must export %s:\n%s", stage, body)
		}
	}
	if !strings.Contains(body, `omi_go_batch_age_samples_total{outcome="ok"} 1`) || !strings.Contains(body, "omi_go_batch_age_observed_at_seconds ") {
		t.Fatalf("leader sample bookkeeping missing:\n%s", body)
	}
	reg2 := prometheus.NewRegistry()
	reg2.MustRegister(other)
	if body = scrape(t, metricsHandler(reg2)); strings.Contains(body, "omi_go_batch_oldest_age_seconds") || strings.Contains(body, "omi_go_batch_held_audio_seconds") {
		t.Fatalf("a follower must export no ages:\n%s", body)
	}
	lead.now = func() time.Time { return now.Add(ageFresh + time.Second) }
	if body = scrape(t, metricsHandler(reg)); strings.Contains(body, "omi_go_batch_oldest_age_seconds") {
		t.Fatalf("a stale sample must be withdrawn:\n%s", body)
	}
}
