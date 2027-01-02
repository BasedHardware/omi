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
	t.Parallel()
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
	run(session.Soniox, 600, func(_ queue.Admitting, c session.Chunk, _ string) {
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET lease_until=clock_timestamp(),
			metadata=COALESCE(metadata,'{}'::jsonb)||'{"vendor_resend":"lease_expired"}'::jsonb WHERE chunk_key=$1`, c.Key); err != nil {
			t.Fatal(err)
		}
		for range 2 {
			if err := s.ExpireAuthorized(ctx, DefaultMaxAttempts); err != nil {
				t.Fatal(err)
			}
		}
	})
	wantAudio(t, reg, map[string]float64{
		correctness + "|event=admitted":                        6,
		correctness + "|event=failed":                          3, // abandoned modulate, refused soniox, expired soniox
		completedA + "|outcome=success":                        0, // vendor completions are not GPU audio
		completedA + "|outcome=silence":                        0,
		vendorA + "|outcome=ok|provider=modulate":              2,
		vendorA + "|outcome=abandoned|provider=modulate":       1,
		vendorA + "|outcome=empty_validated|provider=soniox":   1,
		vendorA + "|outcome=abandoned|provider=soniox":         1,
		vendorA + "|outcome=ok|provider=soniox":                0,
		vendorA + "|outcome=empty_validated|provider=modulate": 0,
	})
}

func TestVendorAttemptNamesPaidAttemptsOnly(t *testing.T) {
	t.Parallel()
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

// The ready age counts only what a claim could take; the held age counts parked chunks and
// entitlement-held GPU chunks. Each read must be an index range read that stops at its first match.
func TestAgeSampleReadsAndPlans(t *testing.T) {
	t.Parallel()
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
	now := time.Now().UTC().Truncate(time.Second)
	if got, err := s.AgeSample(t.Context(), now, 3); err != nil || got != (Ages{}) {
		t.Fatalf("empty = %+v, %v", got, err)
	}
	ctx := t.Context()
	add := func(uid string, capture float64, route session.Route) session.Chunk {
		var c session.Chunk
		if err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			c = addComputeChunk(t, s, sc.Admitting(), capture, route)
			return nil
		}); err != nil {
			t.Fatal(err)
		}
		return c
	}
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	add("owner", 100, session.GPU) // claimable, received 90 s ago
	parked := add("owner", 200, session.GPU)
	exec(`UPDATE session_chunks SET ready_at='infinity',allowance_deadline=$2::timestamptz+interval '6 days'-interval '2 hours',
		capture_end_s=capture_start_s+3 WHERE chunk_key=$1`, parked.Key, now)
	// An older chunk nobody can claim: its owner is deleted, or privacy-refused.
	add("deleted", 300, session.GPU)
	add("refused", 400, session.GPU)
	// A GPU chunk whose owner has an unresolved entitlement is held, not ready.
	add("entitled", 500, session.GPU)
	exec(`UPDATE sessions SET deleted_at=$1 WHERE uid='deleted'`, now)
	exec(`INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('refused',now(),1,'',true,false)`)
	exec(`UPDATE queue_tenants SET entitlement_check_at=$1 WHERE uid='entitled'`, now)
	exec(`UPDATE session_chunks SET received_at=$1::timestamptz-interval '3 hours' WHERE uid IN ('deleted','refused')`, now)
	exec(`UPDATE session_chunks SET received_at=$1::timestamptz-interval '1 hour' WHERE uid='entitled'`, now)
	exec(`UPDATE session_chunks SET received_at=$1::timestamptz-interval '90 seconds' WHERE capture_start_s=100`, now)
	exec(`UPDATE session_chunks SET ready_at=$1::timestamptz-interval '1 minute' WHERE capture_start_s=100`, now)
	exec(`UPDATE sessions SET last_chunk_at=$1::timestamptz-interval '10 minutes' WHERE uid='owner'`, now)
	got, err := s.AgeSample(ctx, now, 3)
	if err != nil {
		t.Fatal(err)
	}
	// ready: only the owner's claimable chunk (90 s), not the 3 h deleted and refused ones or the entitled one.
	// held: the parked chunk (2 h from its deadline) is older than the entitled GPU chunk (1 h).
	if got.ReadyChunk != 90 || got.HeldChunk != 2*3600 || got.HeldAudioSeconds != 3+1 || got.HeldTruncated {
		t.Fatalf("ages = %+v", got)
	}
	if got.UnpublishedSession < 600 {
		t.Fatalf("unpublished = %v, want at least the 10 minute old session", got.UnpublishedSession)
	}
	exec(`ANALYZE session_chunks; ANALYZE sessions`)
	for name, c := range map[string]struct {
		sql, index string
		args       []any
	}{
		"ready":    {readyAgeSQL, "session_claim_lane", []any{session.GPU, true, 7200.0, 0, 0, 3, now}},
		"parked":   {parkedHeldAgeSQL, "session_unfunded_expiry", []any{now}},
		"entitled": {entitledHeldAgeSQL, "session_chunks_pull", []any{now}}, // the route index; a seq scan would not name it
	} {
		if plan := explain(t, s, c.sql, c.args...); !strings.Contains(plan, c.index) {
			t.Errorf("%s read does not use %s:\n%s", name, c.index, plan)
		}
	}
}

func explain(t *testing.T, s *Store, sql string, args ...any) string {
	t.Helper()
	// Force the planner to price a large table: with 160 rows a sequential scan always wins.
	conn, err := s.pool.Acquire(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Release()
	if _, err = conn.Exec(t.Context(), "SET enable_seqscan=off"); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if _, resetErr := conn.Exec(t.Context(), "RESET enable_seqscan"); resetErr != nil {
			t.Error(resetErr)
		}
	}()
	rows, err := conn.Query(t.Context(), "EXPLAIN "+sql, args...)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	var out strings.Builder
	for rows.Next() {
		var line string
		if err := rows.Scan(&line); err != nil {
			t.Fatal(err)
		}
		out.WriteString(line + "\n")
	}
	if err := rows.Err(); err != nil {
		t.Fatal(err)
	}
	return out.String()
}
