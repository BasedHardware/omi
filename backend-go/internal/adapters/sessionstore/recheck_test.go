package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestGPURecheckRequiresCurrentPaidReservation(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		platform := addFundedChunk(t, s, a, 100, session.GPU, session.PlatformFunded)
		byok := addFundedChunk(t, s, a, 102, session.GPU, session.BYOKFunded)
		claims, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute)
		if err != nil || len(claims) != 2 {
			t.Fatalf("claim = %+v, %v", claims, err)
		}
		check := func(key session.IdempotencyKey, token string, want bool) {
			t.Helper()
			if got, err := s.RecheckGPU(ctx, a, key, token); err != nil || got != want {
				t.Fatalf("recheck = %t, %v, want %t", got, err, want)
			}
		}
		first, second := claims[0].Reservation(), claims[1].Reservation()
		for _, claim := range claims {
			key, token := claim.Chunk.Key, claim.Reservation()
			check(key, token, false)
			if granted, err := s.Authorize(ctx, a, key, token); err != nil || !granted {
				t.Fatalf("initial grant = %t, %v", granted, err)
			}
			check(key, token, true)
			check(key, token, true)
			if granted, err := s.Authorize(ctx, a, key, token); err != nil || granted {
				t.Fatalf("duplicate grant = %t, %v", granted, err)
			}
			if released, err := s.Release(ctx, a, key, token, 0); err != nil || released {
				t.Fatalf("reopened paid reservation = %t, %v", released, err)
			}
		}
		check(platform.Key, second, false)
		check(byok.Key, first, false)
		holdEntitlement(t, s, true)
		check(platform.Key, first, false)
		check(byok.Key, second, true)
		holdEntitlement(t, s, false)
		check(platform.Key, first, true)
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=statement_timestamp() WHERE chunk_key=$1", platform.Key); err != nil {
			return err
		}
		check(platform.Key, first, false)
		if _, err := s.pool.Exec(ctx, "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),1,'memo',true,false)"); err != nil {
			return err
		}
		check(byok.Key, second, false)
		if _, err := s.pool.Exec(ctx, "UPDATE session_owner_privacy SET refused=false WHERE uid='owner'"); err != nil {
			return err
		}
		check(byok.Key, second, true)
		if _, err := s.pool.Exec(ctx, "UPDATE sessions SET deleted_at=statement_timestamp() WHERE uid='owner'"); err != nil {
			return err
		}
		check(byok.Key, second, false)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if seconds, calls := ownerUsage(t, s); seconds != 0 || calls != 0 {
		t.Fatalf("rechecks metered %v seconds and %d calls", seconds, calls)
	}
}
