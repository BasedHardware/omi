package main

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func TestParkedSamplesComeFromTheLeaderOnly(t *testing.T) {
	store, _, pool, _ := openSessionHTTPTestStores(t)
	ctx := t.Context()
	now := time.Now().UTC()
	if _, err := pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s',100,101)`); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state,allowance_deadline)
		SELECT 'owner','s',route,100,101,route,'pending',$1::timestamptz+interval '4 days' FROM unnest(ARRAY['gpu','soniox']) route`, now); err != nil {
		t.Fatal(err)
	}
	dsn := pool.Config().ConnString()
	holder, follower := &leader{dsn: dsn}, &leader{dsn: dsn}
	t.Cleanup(func() { holder.Close(context.Background()); follower.Close(context.Background()) })
	lead, other := newParkedCollector(store, holder), newParkedCollector(store, follower)
	lead.now = func() time.Time { return now }
	reg, reg2 := prometheus.NewRegistry(), prometheus.NewRegistry()
	reg.MustRegister(lead)
	reg2.MustRegister(other)
	const family = "omi_go_batch_parked_"
	if body := scrape(t, metricsHandler(reg)); strings.Contains(body, family) {
		t.Fatalf("no sample yet must export nothing:\n%s", body)
	}
	for _, c := range []*parkedCollector{lead, other} {
		if err := c.refresh(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if body := scrape(t, metricsHandler(reg2)); strings.Contains(body, family) {
		t.Fatalf("a follower must export nothing:\n%s", body)
	}
	wantSample := func() {
		t.Helper()
		body := scrape(t, metricsHandler(reg))
		for _, line := range []string{
			`chunks{age="1d_3d",route="gpu"} 1`, `chunks{age="1d_3d",route="soniox"} 1`, `chunks{age="1d_3d",route="modulate"} 0`,
			`chunks{age="lt_1d",route="gpu"} 0`, `chunks{age="3d_6d",route="gpu"} 0`, `people 1`, `truncated 0`,
		} {
			if !strings.Contains(body, family+line+"\n") {
				t.Fatalf("missing %s:\n%s", line, body)
			}
		}
	}
	wantSample()

	// A failed read keeps the last sample until it is stale, and never exports zeros.
	if _, err := pool.Exec(ctx, "ALTER TABLE session_chunks RENAME TO unavailable"); err != nil {
		t.Fatal(err)
	}
	now = now.Add(parkedFresh)
	if err := lead.refresh(ctx); err == nil {
		t.Fatal("a failed read must be reported")
	}
	wantSample()
	now = now.Add(time.Second)
	if body := scrape(t, metricsHandler(reg)); strings.Contains(body, family) {
		t.Fatalf("a stale sample must be withdrawn:\n%s", body)
	}
}
