package sessionstore

import (
	"crypto/sha256"
	"encoding/json"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func addFundedChunk(t *testing.T, s *Store, a queue.Admitting, capture float64, route session.Route, funding session.Funding) session.Chunk {
	t.Helper()
	meta, err := json.Marshal(session.Metadata{EngineEpoch: 1, Funding: funding})
	if err != nil {
		t.Fatal(err)
	}
	uid := a.Tenant()
	key := session.Key(uid, capture, sha256.Sum256([]byte("clip")))
	c, _, err := s.Admit(t.Context(), a, session.Chunk{UID: uid, Key: key, CaptureStart: capture, CaptureEnd: capture + 1,
		State: session.Pending, Route: route, Metadata: meta, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}})
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func holdEntitlement(t *testing.T, s *Store, held bool) {
	t.Helper()
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('owner') ON CONFLICT DO NOTHING"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE queue_tenants SET entitlement_check_at=CASE WHEN $1 THEN statement_timestamp() END
		WHERE uid='owner'`, held); err != nil {
		t.Fatal(err)
	}
}

func processHeld(t *testing.T, s *Store, q *queue.Store) {
	t.Helper()
	if err := q.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		v, err := s.ProcessHeld(t.Context(), sc.Admitting(), "explicit-choice", AudioPlan{NewFree: true, Now: time.Unix(1800000000, 0)})
		if err == nil && v.State != "processing" {
			t.Fatalf("process = %+v", v)
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
}

func ownerUsage(t *testing.T, s *Store) (seconds float64, calls int64) {
	t.Helper()
	if err := s.pool.QueryRow(t.Context(), `SELECT COALESCE(sum(speech_seconds),0),COALESCE(sum(paid_calls),0)
		FROM owner_usage WHERE uid='owner'`).Scan(&seconds, &calls); err != nil {
		t.Fatal(err)
	}
	return seconds, calls
}

// TestBYOKChunksBypassEntitlementHoldAndMetering pins Python's admission
// contract (c): BYOK funding is decided once at admission, is never re-held
// by the keyless dispatch check, and is not charged to the owner's platform
// usage. Platform chunks in the same session keep today's hold and metering.
func TestBYOKChunksBypassEntitlementHoldAndMetering(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	holdEntitlement(t, s, true)
	var platform, byok session.Chunk
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		platform = addFundedChunk(t, s, sc.Admitting(), 100, session.GPU, session.PlatformFunded)
		byok = addFundedChunk(t, s, sc.Admitting(), 101.5, session.GPU, session.BYOKFunded)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if platform.SessionID != byok.SessionID {
		t.Fatalf("chunks split across sessions: %q %q", platform.SessionID, byok.SessionID)
	}
	claims, err := s.Claim(ctx, session.GPU, 4, 10, time.Minute)
	if err != nil || len(claims) != 1 || claims[0].Chunk.Key != byok.Key {
		t.Fatalf("held tenant claims = %+v, %v; want only the BYOK chunk", claims, err)
	}
	settle := func(c session.Chunk, token string, seconds float64) {
		t.Helper()
		settleErr := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			a := sc.Admitting()
			if granted, authErr := s.Authorize(ctx, a, c.Key, token); authErr != nil || !granted {
				t.Fatalf("authorize %s = %t, %v", c.Key, granted, authErr)
			}
			result := session.Result{SpeechSeconds: seconds, Paid: true, Payload: []byte(`{"speech_seconds":1}`)}
			if changed, chunkErr := s.Settle(ctx, a, c.Key, token, result); chunkErr != nil || !changed {
				t.Fatalf("settle %s = %t, %v", c.Key, changed, chunkErr)
			}
			return nil
		})
		if settleErr != nil {
			t.Fatal(settleErr)
		}
	}
	settle(byok, claims[0].Reservation(), .75)
	if seconds, calls := ownerUsage(t, s); seconds != 0 || calls != 0 {
		t.Fatalf("BYOK settlement metered %v seconds and %d calls", seconds, calls)
	}
	var row session.Chunk
	if err = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		var lookupErr error
		row, lookupErr = s.Lookup(ctx, sc.Admitting(), byok.Key)
		return lookupErr
	}); err != nil || row.State != session.Complete || !row.Paid || row.SpeechSeconds != .75 {
		t.Fatalf("BYOK chunk keeps its cost evidence: %+v, %v", row, err)
	}

	holdEntitlement(t, s, false)
	processHeld(t, s, q)
	claims, err = s.Claim(ctx, session.GPU, 4, 10, time.Minute)
	if err != nil || len(claims) != 1 || claims[0].Chunk.Key != platform.Key {
		t.Fatalf("released tenant claims = %+v, %v", claims, err)
	}
	settle(platform, claims[0].Reservation(), .5)
	if seconds, calls := ownerUsage(t, s); seconds != .5 || calls != 1 {
		t.Fatalf("platform settlement metered %v seconds and %d calls, want 0.5 and 1", seconds, calls)
	}
}

// TestBYOKVendorAndExpiredGrantsAreNotMetered covers the other two paths that
// charge owner_usage: a vendor settlement and an abandoned paid reservation.
func TestBYOKVendorAndExpiredGrantsAreNotMetered(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		addFundedChunk(t, s, sc.Admitting(), 100, session.Modulate, session.BYOKFunded)
		addFundedChunk(t, s, sc.Admitting(), 5000, session.GPU, session.BYOKFunded)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	vendor, err := s.Claim(ctx, session.Modulate, 1, 7200, time.Minute)
	if err != nil || len(vendor) != 1 {
		t.Fatalf("vendor claim = %+v, %v", vendor, err)
	}
	gpu, err := s.Claim(ctx, session.GPU, 1, 10, time.Minute)
	if err != nil || len(gpu) != 1 {
		t.Fatalf("gpu claim = %+v, %v", gpu, err)
	}
	err = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		for _, lease := range []Lease{vendor[0], gpu[0]} {
			if granted, authErr := s.Authorize(ctx, a, lease.Chunk.Key, lease.Reservation()); authErr != nil || !granted {
				t.Fatalf("authorize = %t, %v", granted, authErr)
			}
		}
		result := session.Result{SpeechSeconds: 1, Paid: true, Payload: []byte(`{"speech_seconds":1}`)}
		if changed, settleErr := s.Settle(ctx, a, vendor[0].Chunk.Key, vendor[0].Reservation(), result); settleErr != nil || !changed {
			t.Fatalf("vendor settle = %t, %v", changed, settleErr)
		}
		_, execErr := s.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=clock_timestamp() WHERE chunk_key=$1", gpu[0].Chunk.Key)
		return execErr
	})
	if err != nil {
		t.Fatal(err)
	}
	if err = s.ExpireAuthorized(ctx, 1); err != nil {
		t.Fatal(err)
	}
	var paid int
	if err = s.pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE uid='owner' AND paid").Scan(&paid); err != nil || paid != 2 {
		t.Fatalf("paid chunk evidence = %d, %v", paid, err)
	}
	if seconds, calls := ownerUsage(t, s); seconds != 0 || calls != 0 {
		t.Fatalf("BYOK vendor and expired grants metered %v seconds and %d calls", seconds, calls)
	}
}

func TestParkedUploadReleasesOnlyOnChoice(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	if err := q.HoldCondition(ctx, "owner", queue.Entitlement, 1); err != nil {
		t.Fatal(err)
	}
	var platform, byok session.Chunk
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		platform = addFundedChunk(t, s, sc.Admitting(), 100, session.GPU, session.PlatformFunded)
		byok = addFundedChunk(t, s, sc.Admitting(), 102, session.GPU, session.BYOKFunded)
		_, _, err := s.AdmitUpload(ctx, sc.Admitting(), "mixed", []session.Chunk{platform, byok}, session.UploadDetails{Files: 2, Lane: "fresh"})
		return err
	}); err != nil {
		t.Fatal(err)
	}
	check := func(handle string, reason any, poll int) {
		t.Helper()
		err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			status, err := s.Status(ctx, sc.Admitting(), handle)
			if err != nil {
				return err
			}
			raw, err := json.Marshal(status)
			if err != nil {
				return err
			}
			var wire map[string]any
			if err := json.Unmarshal(raw, &wire); err != nil {
				return err
			}
			if wire["reason_code"] != reason || wire["poll_after_ms"] != float64(poll) || wire["retry_after"] != nil || wire["result"] != nil || status.Failed != 0 {
				t.Errorf("want reason %v, poll %d, got %s", reason, poll, raw)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	check(platform.Key.UploadID(), "allowance_held", 300000)
	check(byok.Key.UploadID(), nil, 3000)
	check("mixed", nil, 3000)
	claims, err := s.Claim(ctx, session.GPU, 4, 10, time.Minute)
	if err != nil || len(claims) != 1 || claims[0].Chunk.Key != byok.Key {
		t.Fatalf("held claims = %+v, %v", claims, err)
	}
	check(platform.Key.UploadID(), "allowance_held", 300000)
	if err = q.Release(ctx, "owner", queue.Entitlement, 2); err != nil {
		t.Fatal(err)
	}
	check(platform.Key.UploadID(), "allowance_held", 300000)
	if got, opErr := s.Claim(ctx, session.GPU, 4, 10, time.Minute); opErr != nil || len(got) != 0 {
		t.Fatalf("automatic release = %v %v", got, opErr)
	}
	processHeld(t, s, q)
	check(platform.Key.UploadID(), nil, 3000)
	claims, err = s.Claim(ctx, session.GPU, 4, 10, time.Minute)
	if err != nil || len(claims) != 1 || claims[0].Chunk.Key != platform.Key {
		t.Fatalf("restored claims = %+v, %v", claims, err)
	}
}

// Parked audio lives only in session staging, which the bucket deletes at 7 days:
// the park expires first, fails the chunk and stops offering it as processable.
func TestParkedUploadExpiresBeforeStagingLifecycle(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	if err := q.HoldCondition(ctx, "owner", queue.Entitlement, 1); err != nil {
		t.Fatal(err)
	}
	var platform session.Chunk
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		platform = addFundedChunk(t, s, sc.Admitting(), 100, session.GPU, session.PlatformFunded)
		_, _, err := s.AdmitUpload(ctx, sc.Admitting(), "parked", []session.Chunk{platform}, session.UploadDetails{Files: 1, Lane: "fresh"})
		return err
	}); err != nil {
		t.Fatal(err)
	}
	var ttl float64
	if err := s.pool.QueryRow(ctx, `SELECT extract(epoch FROM allowance_deadline-statement_timestamp())
		FROM session_chunks WHERE chunk_key=$1`, platform.Key).Scan(&ttl); err != nil || ttl <= 5*86400 || ttl >= 7*86400 {
		t.Fatalf("park deadline in %v s, %v", ttl, err)
	}
	if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET allowance_deadline=statement_timestamp()-interval '1 second' WHERE chunk_key=$1", platform.Key); err != nil {
		t.Fatal(err)
	}
	if claims, err := s.Claim(ctx, session.GPU, 4, 10, time.Minute); err != nil || len(claims) != 0 {
		t.Fatalf("expired park claims = %+v, %v", claims, err)
	}
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		status, err := s.Status(ctx, sc.Admitting(), "parked")
		if err != nil {
			return err
		}
		if status.Failed != 1 || status.Reason != "allowance_expired" {
			t.Fatalf("expired park status = %+v", status)
		}
		held, err := s.HeldAudio(ctx, sc.Admitting())
		if err != nil || held.Count != 0 {
			t.Fatalf("expired park still offered: %+v, %v", held, err)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestParkDeadlineFollowsAnOlderStagedObject(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	if err := q.HoldCondition(ctx, "owner", queue.Entitlement, 1); err != nil {
		t.Fatal(err)
	}
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		meta, err := json.Marshal(session.Metadata{EngineEpoch: 1, Funding: session.PlatformFunded})
		if err != nil {
			return err
		}
		// A staged object reused from an earlier attempt three days ago.
		staged := time.Now().Add(-3 * 24 * time.Hour).UnixMicro()
		c := session.Chunk{UID: "owner", Key: session.Key("owner", 100, sha256.Sum256([]byte("clip"))), CaptureStart: 100,
			CaptureEnd: 101, State: session.Pending, Route: session.GPU, Metadata: meta,
			Object: session.ObjectRef{URI: "gs://test/a", Generation: staged}}
		if _, _, err = s.Admit(ctx, sc.Admitting(), c); err != nil {
			return err
		}
		var left float64
		err = s.pool.QueryRow(ctx, `SELECT extract(epoch FROM allowance_deadline-statement_timestamp())
			FROM session_chunks WHERE chunk_key=$1`, c.Key).Scan(&left)
		if err != nil || left < 2.9*86400 || left > 3.1*86400 {
			t.Fatalf("reused object park deadline in %v s, %v", left, err)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestLifecycleMixedTerminalUpload(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		first := addFundedChunk(t, s, a, 100, session.GPU, session.PlatformFunded)
		second := addFundedChunk(t, s, a, 102, session.GPU, session.PlatformFunded)
		_, _, err := s.AdmitUpload(ctx, a, "siblings", []session.Chunk{first, second}, session.UploadDetails{Files: 2, Lane: "fresh"})
		if err != nil {
			return err
		}
		claims, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute)
		if err != nil || len(claims) != 2 {
			t.Fatalf("claims = %v, %v", claims, err)
		}
		for i, c := range claims {
			if ok, opErr := s.Authorize(ctx, a, c.Chunk.Key, c.Reservation()); opErr != nil || !ok {
				t.Fatalf("authorize = %t, %v", ok, opErr)
			}
			if ok, opErr := s.Settle(ctx, a, c.Chunk.Key, c.Reservation(), session.Result{Paid: true, Failed: i == 1}); opErr != nil || !ok {
				t.Fatalf("settle = %t, %v", ok, opErr)
			}
		}
		status, err := s.Status(ctx, a, "siblings")
		if err != nil || status.Status != "partial_failure" || status.Successful != 1 || status.Failed != 1 ||
			status.PollAfter != 0 || status.Result == nil || status.Result.Failed != 1 {
			t.Fatalf("mixed status = %+v, %v", status, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestLifecycleSpeechWithoutText(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := addFundedChunk(t, s, a, 100, session.GPU, session.PlatformFunded)
		leases, err := s.Claim(ctx, session.GPU, 1, 10, time.Minute)
		if err != nil || len(leases) != 1 {
			t.Fatalf("claim = %v, %v", leases, err)
		}
		token := leases[0].Reservation()
		if ok, opErr := s.Authorize(ctx, a, c.Key, token); opErr != nil || !ok {
			t.Fatalf("authorize = %t, %v", ok, opErr)
		}
		if ok, opErr := s.Settle(ctx, a, c.Key, token, session.Result{Paid: true, SpeechDetectedNoText: true}); opErr != nil || !ok {
			t.Fatalf("settle = %t, %v", ok, opErr)
		}
		status, err := s.Status(ctx, a, c.Key.UploadID())
		if err != nil || status.Status != "completed" || status.Failed != 0 || status.Result == nil || !status.Result.SpeechDetectedNoText || len(status.Result.New) != 0 {
			t.Fatalf("retention status = %+v, %v", status, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
