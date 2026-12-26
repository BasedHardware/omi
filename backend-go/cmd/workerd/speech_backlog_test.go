package main

import (
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func TestSpeechBacklogMetrics(t *testing.T) {
	now := time.Now()
	l := &leader{held: true}
	c := newSpeechBacklog(l, nil)
	c.now = func() time.Time { return now }
	reg := prometheus.NewRegistry()
	reg.MustRegister(c)
	check := func(want ...float64) {
		t.Helper()
		vs, err := reg.Gather()
		if err != nil || len(vs) != len(want) {
			t.Fatalf("got %d families, err %v", len(vs), err)
		}
		for i, f := range vs {
			if len(f.Metric) != 1 || len(f.Metric[0].Label) != 0 || f.Metric[0].GetGauge().GetValue() != want[i] {
				t.Fatalf("unexpected metric %v", f)
			}
		}
	}
	check()
	c.last.Store(&speechReading{at: now})
	check(0, 0)
	c.last.Store(&speechReading{2, 9000, now})
	check(2, 9000)
	l.held = false
	check()
	l.held = true
	now = now.Add(7 * time.Minute)
	check()
}

func TestSpeechBacklogLeaderAndReadFailure(t *testing.T) {
	store, _, pool, _ := openSessionHTTPTestStores(t)
	dsn := pool.Config().ConnString()
	a, b := &leader{dsn: dsn}, &leader{dsn: dsn}
	t.Cleanup(func() { a.Close(t.Context()); b.Close(t.Context()) })
	lead := newSpeechBacklog(a, store.SpeechBacklog)
	follower := newSpeechBacklog(b, store.SpeechBacklog)
	for _, c := range []*speechBacklog{lead, follower} {
		if err := c.refresh(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	if lead.last.Load() == nil || follower.last.Load() != nil {
		t.Fatal("only the leader should have a reading")
	}
	if _, err := pool.Exec(t.Context(), "ALTER TABLE session_chunks RENAME TO unavailable_chunks"); err != nil {
		t.Fatal(err)
	}
	if err := lead.refresh(t.Context()); err == nil || lead.last.Load() != nil {
		t.Fatal("failed sample must withdraw gauges")
	}
}
