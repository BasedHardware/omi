package sessionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestPackedClaimAndOnePaidGrantAfterLostResponse(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	setupErr := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		for _, capture := range []float64{103, 100, 3000} {
			key := session.Key("owner", capture, sha256.Sum256([]byte("clip")))
			c := session.Chunk{UID: "owner", Key: key, CaptureStart: capture, CaptureEnd: capture + 1,
				State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}}
			if _, _, err := s.Admit(ctx, sc.Admitting(), c); err != nil {
				return err
			}
		}
		return nil
	})
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	claims, setupErr := s.Claim(ctx, session.GPU, 4, 10, time.Minute)
	if setupErr != nil || len(claims) != 2 || claims[0].Chunk.CaptureStart != 100 || claims[1].Chunk.CaptureStart != 103 {
		t.Fatalf("packed claims: %+v %v", claims, setupErr)
	}
	setupErr = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		claim := claims[1]
		a, key, token := sc.Admitting(), claim.Chunk.Key, claim.Reservation()
		if granted, err := s.Authorize(ctx, a, key, token); err != nil || !granted {
			t.Fatalf("initial grant: %t %v", granted, err)
		}
		if granted, err := s.Authorize(ctx, a, key, token); err != nil || granted {
			t.Fatalf("lost response retried: %t %v", granted, err)
		}
		if released, err := s.Release(ctx, a, key, token, 0); err != nil || released {
			t.Fatalf("release after paid boundary: %t %v", released, err)
		}
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=clock_timestamp() WHERE chunk_key=$1", key); err != nil {
			return err
		}
		more, err := s.Claim(ctx, session.GPU, 4, 10, time.Minute)
		if err != nil || len(more) != 1 || more[0].Chunk.CaptureStart != 3000 {
			t.Fatalf("expired grant claimed again: %+v %v", more, err)
		}
		result := session.Result{SpeechSeconds: .75, Paid: true, Payload: []byte(`{"speech_seconds":0.75}`)}
		for i := range 2 {
			changed, err := s.Settle(ctx, a, key, token, result)
			if err != nil || changed != (i == 0) {
				t.Fatalf("settle %d: %t %v", i, changed, err)
			}
		}
		if same, err := s.SettlementState(ctx, a, key, token, true); err != nil || !same {
			t.Fatalf("saved transcript = %v, %v", same, err)
		}
		// Privacy can withhold text without clearing its revision or speech.
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET result=NULL WHERE chunk_key=$1", key); err != nil {
			return err
		}
		if same, err := s.SettlementState(ctx, a, key, token, false); !errors.Is(err, session.ErrLease) || same {
			t.Errorf("withheld text acknowledged as silence = %v, %v", same, err)
		}
		// A session revision alone cannot prove a particular result was committed.
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET result=$2,result_revision=NULL WHERE chunk_key=$1", key, result.Payload); err != nil {
			return err
		}
		if same, err := s.SettlementState(ctx, a, key, token, true); !errors.Is(err, session.ErrLease) || same {
			t.Fatalf("missing result revision = %v, %v", same, err)
		}
		if changed, err := s.Settle(ctx, a, key, token, result); !errors.Is(err, session.ErrLease) || changed {
			t.Fatalf("unversioned duplicate = %v, %v", changed, err)
		}
		return nil
	})
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	var seconds float64
	var calls, revision int
	setupErr = s.pool.QueryRow(ctx, `SELECT u.speech_seconds,u.paid_calls,s.revision FROM owner_usage u
		JOIN sessions s USING(uid) WHERE u.uid='owner' AND s.session_id=$1`, claims[0].Chunk.SessionID).
		Scan(&seconds, &calls, &revision)
	if setupErr != nil || seconds != .75 || calls != 1 || revision != 1 {
		t.Fatalf("usage and revision: %v %d %d %v", seconds, calls, revision, setupErr)
	}
}

func TestSilenceReplayCannotAcknowledgeATranscript(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := addComputeChunk(t, s, a, 100, session.GPU)
		claims, err := s.Claim(ctx, session.GPU, 1, 10, time.Minute)
		if err != nil || len(claims) != 1 {
			t.Fatalf("claim = %d, %v", len(claims), err)
		}
		token := claims[0].Reservation()
		if ok, err := s.Authorize(ctx, a, c.Key, token); err != nil || !ok {
			t.Fatalf("authorize = %t, %v", ok, err)
		}
		if changed, err := s.Settle(ctx, a, c.Key, token, session.Result{Paid: true}); err != nil || !changed {
			t.Fatalf("silence = %t, %v", changed, err)
		}
		if same, err := s.SettlementState(ctx, a, c.Key, token, false); err != nil || !same {
			t.Fatalf("silence replay = %t, %v", same, err)
		}
		if same, err := s.SettlementState(ctx, a, c.Key, token, true); !errors.Is(err, session.ErrLease) || same {
			t.Fatalf("transcript replay = %t, %v", same, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestExpireAuthorizedSettlesPaidFailureOnce(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := addComputeChunk(t, s, a, 100, session.GPU)
		// No second transcriber. Expiry of attempt five closes the grant.
		s.SecondTranscriber = false
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET attempts=4 WHERE chunk_key=$1", c.Key); err != nil {
			return err
		}
		claims, claimErr := s.ClaimGPU(ctx, 1, 1, 10, time.Minute, 5)
		if claimErr != nil || len(claims) != 1 {
			t.Fatalf("claim = %+v, %v", claims, claimErr)
		}
		token := claims[0].Reservation()
		if granted, err := s.Authorize(ctx, a, c.Key, token); err != nil || !granted {
			t.Fatalf("authorize = %t, %v", granted, err)
		}
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=clock_timestamp() WHERE chunk_key=$1", c.Key); err != nil {
			return err
		}
		for range 2 {
			// The claim above was the last attempt.
			if err := s.ExpireAuthorized(ctx, 5); err != nil {
				return err
			}
		}
		// Expiry can win either before the initial read or while fetching the result.
		if replay, err := s.SettlementState(ctx, a, c.Key, token, true); !errors.Is(err, session.ErrLease) || replay {
			t.Errorf("late replay = %t, %v", replay, err)
		}
		result := session.Result{Paid: true, SpeechSeconds: 1, Payload: []byte(`{"words":[]}`)}
		if changed, err := s.Settle(ctx, a, c.Key, token, result); !errors.Is(err, session.ErrLease) || changed {
			t.Fatalf("late settlement = %t, %v", changed, err)
		}
		row, err := s.Lookup(ctx, a, c.Key)
		if err != nil || row.State != session.Failed || !row.Paid {
			t.Fatalf("expired row = %+v, %v", row, err)
		}
		status, err := s.Status(ctx, a, c.Key.UploadID())
		if err != nil || status.Status != "failed" || status.Processed != 1 {
			t.Fatalf("expired upload status = %+v, %v", status, err)
		}
		rowSession, _, err := readSession(ctx, s.pool, a.Tenant(), c.SessionID, false)
		if err != nil || !rowSession.DrainedEmpty {
			t.Fatalf("session remains blocked = %+v, %v", rowSession, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	// A failed chunk is never metered.
	if seconds, calls := ownerUsage(t, s); seconds != 0 || calls != 0 {
		t.Fatalf("failed chunk metered %v seconds and %d calls", seconds, calls)
	}
}

func addComputeChunk(t *testing.T, s *Store, a queue.Admitting, capture float64, route session.Route) session.Chunk {
	t.Helper()
	uid := a.Tenant()
	key := session.Key(uid, capture, sha256.Sum256([]byte("clip")))
	c, _, err := s.Admit(t.Context(), a, session.Chunk{UID: uid, Key: key, CaptureStart: capture, CaptureEnd: capture + 1,
		State: session.Pending, Route: route, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}})
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func TestClaimSkipsLockedSession(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		addComputeChunk(t, s, sc.Admitting(), 100, session.GPU)
		addComputeChunk(t, s, sc.Admitting(), 3000, session.GPU)
		return nil
	}); err != nil {
		t.Fatal(err)
	}

	tx, beginErr := s.pool.Begin(ctx)
	if beginErr != nil {
		t.Fatal(beginErr)
	}
	defer func() {
		if err := tx.Rollback(ctx); err != nil {
			t.Error(err)
		}
	}()
	var locked float64
	if err := tx.QueryRow(ctx, "SELECT capture_start_s FROM session_chunks ORDER BY received_at,chunk_key LIMIT 1 FOR UPDATE").Scan(&locked); err != nil {
		t.Fatal(err)
	}
	claims, err := s.Claim(ctx, session.GPU, 1, 10, time.Minute)
	if err != nil || len(claims) != 1 || claims[0].Chunk.CaptureStart == locked {
		t.Fatalf("expected one claim from the unlocked session, got %+v, %v", claims, err)
	}
}

func TestAmbientClaimKeepsLateChunksOutOfForegroundPack(t *testing.T) {
	t.Parallel()
	for _, route := range []session.Route{session.GPU, session.Modulate} {
		t.Run(string(route), func(t *testing.T) {
			t.Parallel()
			s, q := testStore(t)
			ctx := t.Context()
			err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				// Same session, identical sync lane. The first chunk missed the
				// 15 minute window by a second. The second is exactly on it.
				old := addFundedChunk(t, s, sc.Admitting(), 100, route, session.PlatformFunded)
				current := addFundedChunk(t, s, sc.Admitting(), 102, route, session.PlatformFunded)
				if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET received_at=to_timestamp(CASE WHEN capture_start_s=100 THEN 1002 ELSE 1003 END)"); err != nil {
					return err
				}
				for _, want := range []session.Chunk{current, old} {
					got, err := s.Claim(ctx, route, 2, 10, time.Minute)
					if err != nil || len(got) != 1 || got[0].Chunk.Key != want.Key {
						t.Fatalf("claim at %v = %+v, %v", want.CaptureStart, got, err)
					}
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestAmbientClaimRollbackAllowsMixedAgePack(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	s.DisableAmbientIdleOnly = true
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		for _, capture := range []float64{100, 102} {
			addFundedChunk(t, s, sc.Admitting(), capture, session.GPU, session.PlatformFunded)
		}
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET received_at=to_timestamp(1002)"); err != nil {
			return err
		}
		got, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute)
		if err != nil || len(got) != 2 {
			t.Fatalf("rollback claim: %+v %v", got, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
