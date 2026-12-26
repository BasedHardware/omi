package main

import (
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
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

func TestCustodyPassReportsItsOwnSuccessAndFailure(t *testing.T) {
	store, _, pool, _ := openSessionHTTPTestStores(t)
	l := &leader{dsn: pool.Config().ConnString()}
	t.Cleanup(func() { l.Close(t.Context()) })
	now := time.Date(2026, 12, 22, 22, 0, 0, 0, time.UTC)
	c := newCustodyCollector(store, clock.Fixed{T: now}, l)
	reg := prometheus.NewRegistry()
	reg.MustRegister(c)
	if err := c.refresh(t.Context()); err != nil {
		t.Fatal(err)
	}
	body := scrape(t, metricsHandler(reg))
	for _, want := range []string{
		`omi_go_batch_custody_passes_total{outcome="ok"} 1`,
		"omi_go_batch_custody_last_success_timestamp_seconds 1.7979768e+09",
		"omi_go_batch_paid_unprocessed_owners_over_24h 0",
		"omi_go_batch_retained_without_conversation_owners_over_2h 0",
	} {
		if !strings.Contains(body, want) {
			t.Fatalf("missing %q in\n%s", want, body)
		}
	}
	// The full counts wait custodyEvery, also after a pass that failed.
	c.clock = clock.Fixed{T: now.Add(custodyEvery - time.Second)}
	if err := c.refresh(t.Context()); err != nil {
		t.Fatal(err)
	}
	if body = scrape(t, metricsHandler(reg)); !strings.Contains(body, `omi_go_batch_custody_passes_total{outcome="ok"} 1`) {
		t.Fatalf("a second pass ran too early:\n%s", body)
	}
	c.clock = clock.Fixed{T: now.Add(custodyEvery)}
	// A database that can no longer be read counts an error; the counts then age out and the
	// last-success time stays at the old value, which is what an alert reads.
	pool.Close()
	if err := c.refresh(t.Context()); err == nil {
		t.Fatal("a closed database must fail the pass")
	}
	if body = scrape(t, metricsHandler(reg)); !strings.Contains(body, `omi_go_batch_custody_passes_total{outcome="error"} 1`) {
		t.Fatalf("a failed pass must be counted:\n%s", body)
	}
	if err := c.refresh(t.Context()); err == nil {
		t.Fatal("the unpublished count still runs on a closed database")
	}
	if body = scrape(t, metricsHandler(reg)); !strings.Contains(body, `omi_go_batch_custody_passes_total{outcome="error"} 1`) ||
		!strings.Contains(body, "omi_go_batch_paid_unprocessed_owners_over_24h 0") {
		t.Fatalf("a failed pass must wait for its next turn and leave the last counts:\n%s", body)
	}
	c.clock = clock.Fixed{T: now.Add(custodyFresh + time.Minute)}
	body = scrape(t, metricsHandler(reg))
	if strings.Contains(body, "omi_go_batch_paid_unprocessed_owners_over_24h ") ||
		!strings.Contains(body, "omi_go_batch_custody_last_success_timestamp_seconds ") {
		t.Fatalf("stale counts must be withdrawn, last success kept:\n%s", body)
	}
}

func TestAgeSamplesComeFromTheLeaderOnly(t *testing.T) {
	store, privacy, pool, _ := openSessionHTTPTestStores(t)
	dsn := pool.Config().ConnString()
	holder, follower := &leader{dsn: dsn}, &leader{dsn: dsn}
	t.Cleanup(func() { holder.Close(t.Context()); follower.Close(t.Context()) })
	now := time.Date(2026, 12, 22, 22, 0, 0, 0, time.UTC)
	lead, other := newAgeCollector(store, privacy, holder, 3), newAgeCollector(store, privacy, follower, 3)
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
	// The backlog sample has its own, slower turn and outlives the ages.
	lead.now = func() time.Time { return now.Add(ageFresh + time.Second) }
	if body = scrape(t, metricsHandler(reg)); strings.Contains(body, `stage="ready_chunk"`) || strings.Contains(body, `stage="held_chunk"`) ||
		!strings.Contains(body, `omi_go_batch_oldest_age_seconds{stage="unpublished_session"} 0`) || !strings.Contains(body, "omi_go_batch_held_audio_seconds 0") {
		t.Fatalf("a stale sample must be withdrawn and the backlog sample kept:\n%s", body)
	}
	if err := lead.refresh(t.Context()); err != nil || !lead.backlog.at.Equal(now) {
		t.Fatalf("the backlog was read again after %v: %v", lead.backlog.at.Sub(now), err)
	}
	lead.now = func() time.Time { return now.Add(backlogEvery) }
	if err := lead.refresh(t.Context()); err != nil || !lead.backlog.at.Equal(now.Add(backlogEvery)) {
		t.Fatalf("the backlog was not read on its turn: %v", err)
	}
	lead.now = func() time.Time { return now.Add(backlogEvery + backlogFresh + time.Second) }
	if body = scrape(t, metricsHandler(reg)); strings.Contains(body, "omi_go_batch_held_audio") || strings.Contains(body, "omi_go_batch_oldest_age_seconds") {
		t.Fatalf("a stale backlog sample must be withdrawn:\n%s", body)
	}
}

// A replica that lost leadership must stop serving its last custody reading, or two replicas
// would report different owner counts and a stale one could outlive the leader's real value.
func TestFormerLeaderServesNoCustodyReading(t *testing.T) {
	store, _, pool, _ := openSessionHTTPTestStores(t)
	l := &leader{dsn: pool.Config().ConnString()}
	c := newCustodyCollector(store, clock.Fixed{T: time.Date(2026, 12, 22, 22, 0, 0, 0, time.UTC)}, l)
	reg := prometheus.NewRegistry()
	reg.MustRegister(c)
	if err := c.refresh(t.Context()); err != nil {
		t.Fatal(err)
	}
	if body := scrape(t, metricsHandler(reg)); !strings.Contains(body, "omi_go_batch_paid_unprocessed_owners_over_24h ") {
		t.Fatalf("the leader must serve its reading:\n%s", body)
	}
	l.Close(t.Context())
	body := scrape(t, metricsHandler(reg))
	for _, gone := range []string{"omi_go_batch_paid_unprocessed_owners_over_24h ", "omi_go_batch_retained_without_conversation_owners_over_2h ", "omi_go_batch_custody_last_success_timestamp_seconds "} {
		if strings.Contains(body, gone) {
			t.Fatalf("a former leader still serves %q:\n%s", gone, body)
		}
	}
	if !strings.Contains(body, `omi_go_batch_custody_passes_total{outcome="ok"} 1`) {
		t.Fatalf("the pass counter must stay:\n%s", body)
	}
}
