package sessionstore

import (
	"context"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestParkedSample(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Now().UTC().Truncate(time.Second)
	check := func(scan int64, want Parked) {
		t.Helper()
		if got, err := s.parkedSample(ctx, now, scan); err != nil || got.People != want.People || got.Truncated || !maps.Equal(got.Routes, want.Routes) {
			t.Fatalf("parked = %+v, %v, want %+v", got, err, want)
		}
	}
	check(10, Parked{})

	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('both'),('one'),('gone'),('idle');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) SELECT uid,'s',100,101 FROM queue_tenants;
		UPDATE sessions SET deleted_at=now() WHERE uid='gone'`); err != nil {
		t.Fatal(err)
	}
	for key, c := range map[string]struct {
		uid   string
		state session.State
		route session.Route
		age   time.Duration // since parking; negative is not parked
	}{
		"fresh":      {"both", session.Pending, session.GPU, time.Hour},
		"other":      {"both", session.Pending, session.Soniox, time.Hour},
		"one-day":    {"one", session.Pending, session.GPU, 24 * time.Hour},
		"three-days": {"one", session.Pending, session.GPU, 72 * time.Hour},
		"last":       {"gone", session.Pending, session.Modulate, 6*24*time.Hour - time.Second},
		"expired":    {"idle", session.Pending, session.GPU, 6 * 24 * time.Hour},
		"settled":    {"idle", session.Complete, session.GPU, time.Hour},
		"ready":      {"idle", session.Pending, session.GPU, -1},
	} {
		if _, err := s.pool.Exec(ctx, `INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state,allowance_deadline)
			VALUES ($1,'s',$2,100,101,$3,$4,$5)`, c.uid, key, c.route, c.state, parkedUntil(now, c.age)); err != nil {
			t.Fatal(err)
		}
	}
	want := Parked{People: 3, Routes: map[session.Route]ParkedAges{
		session.GPU: {Under1d: 1, From1dTo3d: 1, From3dTo6d: 1}, session.Soniox: {Under1d: 1}, session.Modulate: {From3dTo6d: 1}}}
	check(5, want) // exactly at the cap is still exact
	if got, err := s.parkedSample(ctx, now, 4); err != nil || !got.Truncated {
		t.Fatalf("above the cap = %+v, %v", got, err)
	}

	canceled, cancel := context.WithCancel(ctx)
	cancel()
	if got, err := s.ParkedSample(canceled, now); err == nil || got.Routes != nil {
		t.Fatalf("failed read = %+v, %v", got, err)
	}
}

func parkedUntil(now time.Time, age time.Duration) *time.Time {
	if age < 0 {
		return nil
	}
	deadline := now.Add(6*24*time.Hour - age)
	return &deadline
}

// Settled chunks outnumber parked ones, as in a table that keeps its history.
func TestParkedSamplePlan(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) SELECT 'u'||n FROM generate_series(0,99) n;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) SELECT uid,'s',100,101 FROM queue_tenants;
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state,metadata,allowance_deadline)
		SELECT 'u'||n%100,'s','c'||n,100,101,'gpu',CASE WHEN n%10=0 THEN 'pending' ELSE 'complete' END,
			jsonb_build_object('pad',repeat('x',400)),CASE WHEN n%10=0 THEN now()+n*interval '10 seconds' END
		FROM generate_series(1,30000) n;
		ANALYZE session_chunks`); err != nil {
		t.Fatal(err)
	}
	if plan := explain(t, s, parkedSQL, time.Now(), parkedScan+1); !strings.Contains(plan, "session_unfunded_expiry") {
		t.Errorf("parked read does not use its index:\n%s", plan)
	}
}
