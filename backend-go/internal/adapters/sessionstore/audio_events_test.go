package sessionstore

import (
	"os"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// audioTotals gathers every audio counter as "name{labels}" to seconds.
func audioTotals(t *testing.T, reg *prometheus.Registry) map[string]float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]float64{}
	for _, f := range families {
		for _, m := range f.GetMetric() {
			key := f.GetName()
			for _, l := range m.GetLabel() {
				key += "|" + l.GetName() + "=" + l.GetValue()
			}
			out[key] = m.GetCounter().GetValue()
		}
	}
	return out
}

func wantAudio(t *testing.T, reg *prometheus.Registry, want map[string]float64) {
	t.Helper()
	got := audioTotals(t, reg)
	for k, v := range want {
		if got[k] != v {
			t.Errorf("%s = %v, want %v (all: %v)", k, got[k], v, got)
		}
	}
}

const (
	correctness = "omi_batch_pipeline_correctness_audio_seconds_total"
	completedA  = "omi_batch_pipeline_completed_audio_seconds_total"
	vendorA     = "omi_batch_pipeline_vendor_attempt_audio_seconds_total"
)

// Every committed transition counts once, and a repeat of it (a second upload of the same
// chunk, a duplicate settle, a replayed receipt, a repeated expiry sweep) counts nothing.
func TestAudioCountersCountEachChunkOncePerRealEvent(t *testing.T) {
	s, q := testStore(t)
	// Replay stamps the staged object for purge, a column the privacy schema adds.
	raw, err := os.ReadFile("../sessionprivacy/migrations/005_refused_staging.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(t.Context(), string(raw)); err != nil {
		t.Fatal(err)
	}
	reg := prometheus.NewRegistry()
	if err := s.RegisterAudioEvents(reg); err != nil {
		t.Fatal(err)
	}
	if err := s.RegisterAudioEvents(reg); err != nil {
		t.Fatalf("second registration on one registry: %v", err)
	}
	ctx := t.Context()
	run := func(route session.Route, capture float64, steps func(a queue.Admitting, c session.Chunk, token string)) {
		t.Helper()
		err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			a := sc.Admitting()
			c := addComputeChunk(t, s, a, capture, route)
			addComputeChunk(t, s, a, capture, route) // the same chunk uploaded again
			leases, err := s.Claim(ctx, route, 1, 10, time.Minute)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim %v: %d, %v", route, len(leases), err)
			}
			token := leases[0].Reservation()
			if ok, err := s.Authorize(ctx, a, c.Key, token); err != nil || !ok {
				t.Fatalf("authorize: %v %v", ok, err)
			}
			steps(a, c, token)
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	settle := func(a queue.Admitting, c session.Chunk, token string, r session.Result) {
		t.Helper()
		for i := range 2 {
			if changed, err := s.Settle(ctx, a, c.Key, token, r); err != nil || changed != (i == 0) {
				t.Fatalf("settle #%d: %v %v", i, changed, err)
			}
		}
	}
	words := []byte(`{"words":[]}`)
	run(session.Modulate, 100, func(a queue.Admitting, c session.Chunk, token string) {
		settle(a, c, token, session.Result{Paid: true, Payload: words, SpeechSeconds: 1})
	})
	run(session.Modulate, 200, func(a queue.Admitting, c session.Chunk, token string) {
		settle(a, c, token, session.Result{Paid: true, Failed: true})
	})
	run(session.Soniox, 300, func(a queue.Admitting, c session.Chunk, token string) {
		settle(a, c, token, session.Result{Paid: true}) // empty reply, no speech detected
	})
	run(session.Soniox, 400, func(a queue.Admitting, c session.Chunk, token string) {
		settle(a, c, token, session.Result{Paid: false, Failed: true}) // refused before any send: no vendor audio
	})
	run(session.Modulate, 500, func(a queue.Admitting, c session.Chunk, token string) {
		if err := s.RecordVendorReceipt(ctx, a, c.Key, token, session.Result{Paid: true, Payload: words, SpeechSeconds: 1}); err != nil {
			t.Fatal(err)
		}
		for i := range 2 { // the worker died before settling: replay settles once
			if replayed, err := s.ReplayVendorReceipt(ctx, session.Modulate); err != nil || replayed != (i == 0) {
				t.Fatalf("replay #%d: %v %v", i, replayed, err)
			}
		}
	})
	run(session.Soniox, 600, func(a queue.Admitting, c session.Chunk, token string) {
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=clock_timestamp() WHERE chunk_key=$1", c.Key); err != nil {
			t.Fatal(err)
		}
		for range 2 {
			if err := s.ExpireAuthorized(ctx); err != nil {
				t.Fatal(err)
			}
		}
	})
	wantAudio(t, reg, map[string]float64{
		correctness + "|event=admitted":                        6,
		correctness + "|event=failed":                          3, // abandoned modulate, refused soniox, expired soniox
		completedA + "|outcome=success":                        2,
		completedA + "|outcome=silence":                        1,
		vendorA + "|outcome=ok|provider=modulate":              2,
		vendorA + "|outcome=abandoned|provider=modulate":       1,
		vendorA + "|outcome=empty_validated|provider=soniox":   1,
		vendorA + "|outcome=abandoned|provider=soniox":         1,
		vendorA + "|outcome=ok|provider=soniox":                0,
		vendorA + "|outcome=empty_validated|provider=modulate": 0,
	})
}

func TestVendorAttemptNamesPaidAttemptsOnly(t *testing.T) {
	for _, c := range []struct {
		route                   session.Route
		paid, failed, payload   bool
		wantVendor, wantOutcome string
	}{
		{session.Modulate, true, false, true, "modulate", "ok"},
		{session.Soniox, true, false, false, "soniox", "empty_validated"},
		{session.Soniox, true, true, false, "soniox", "abandoned"},
		{session.Soniox, false, true, false, "", ""},
		{session.GPU, true, false, true, "", ""},
	} {
		v, o := vendorAttempt(c.route, c.paid, c.failed, c.payload)
		if v != c.wantVendor || o != c.wantOutcome {
			t.Errorf("%+v = %q,%q", c, v, o)
		}
	}
}

// The three reads must be index range reads that stop at their first match.
func TestAgeSampleReadsAndPlans(t *testing.T) {
	s, q := testStore(t)
	for _, f := range []string{"006_publication.sql", "007_publication_parked.sql"} {
		raw, err := os.ReadFile("../sessionprivacy/migrations/" + f)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := s.pool.Exec(t.Context(), string(raw)); err != nil {
			t.Fatal(err)
		}
	}
	now := time.Date(2026, 12, 22, 12, 0, 0, 0, time.UTC)
	if got, err := s.AgeSample(t.Context(), now); err != nil || got != (Ages{}) {
		t.Fatalf("empty = %+v, %v", got, err)
	}
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		addComputeChunk(t, s, a, 100, session.GPU)         // ready
		held := addComputeChunk(t, s, a, 200, session.GPU) // parked, 3 s of audio
		_, err := s.pool.Exec(ctx, `UPDATE session_chunks SET ready_at='infinity',allowance_deadline=$2::timestamptz+interval '6 days'-interval '2 hours',
			capture_end_s=capture_start_s+3 WHERE chunk_key=$1`, held.Key, now)
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET received_at=$1::timestamptz-interval '90 seconds' WHERE capture_start_s=100`, now); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET ready_at=$1::timestamptz-interval '1 minute' WHERE capture_start_s=100`, now); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE sessions SET last_chunk_at=$1::timestamptz-interval '10 minutes'`, now); err != nil {
		t.Fatal(err)
	}
	got, err := s.AgeSample(ctx, now)
	if err != nil {
		t.Fatal(err)
	}
	if got.ReadyChunk != 90 || got.HeldChunk != 2*3600 || got.HeldAudioSeconds != 3 || got.HeldTruncated || got.UnpublishedSession != 600 {
		t.Fatalf("ages = %+v", got)
	}
	if _, err := s.pool.Exec(ctx, `ANALYZE session_chunks; ANALYZE sessions`); err != nil {
		t.Fatal(err)
	}
	for name, c := range map[string]struct{ sql, index string }{
		"ready": {readyAgeSQL, "session_claim_lane"},
		"held":  {heldAgeSQL, "session_unfunded_expiry"},
	} {
		if plan := explain(t, s, c.sql, now); !strings.Contains(plan, c.index) {
			t.Errorf("%s read does not use %s:\n%s", name, c.index, plan)
		}
	}
}
