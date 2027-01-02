package sessionstore

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestGPURecheckRequiresCurrentPaidReservation(t *testing.T) {
	t.Parallel()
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
		checkClosed := func(key session.IdempotencyKey, token string) {
			t.Helper()
			check(key, token, false)
			if changed, err := s.DeferAuthorizedGPU(ctx, a, key, token, time.Minute); err != nil || changed {
				t.Fatalf("defer crossed fence = %t, %v", changed, err)
			}
			if _, err := s.FailGPU(ctx, a, key, token, DefaultMaxAttempts, false); !errors.Is(err, session.ErrLease) {
				t.Fatalf("retry crossed fence: %v", err)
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
		checkClosed(platform.Key, second)
		check(byok.Key, first, false)
		holdEntitlement(t, s, true)
		check(platform.Key, first, false)
		check(byok.Key, second, true)
		holdEntitlement(t, s, false)
		check(platform.Key, first, true)
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=statement_timestamp() WHERE chunk_key=$1", platform.Key); err != nil {
			return err
		}
		checkClosed(platform.Key, first)
		if _, err := s.pool.Exec(ctx, "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),1,'memo',true,false)"); err != nil {
			return err
		}
		checkClosed(byok.Key, second)
		if _, err := s.pool.Exec(ctx, "UPDATE session_owner_privacy SET refused=false WHERE uid='owner'"); err != nil {
			return err
		}
		check(byok.Key, second, true)
		if _, err := s.pool.Exec(ctx, "UPDATE sessions SET deleted_at=statement_timestamp() WHERE uid='owner'"); err != nil {
			return err
		}
		checkClosed(byok.Key, second)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if seconds, calls := ownerUsage(t, s); seconds != 0 || calls != 0 {
		t.Fatalf("rechecks metered %v seconds and %d calls", seconds, calls)
	}
}

func TestDeferAuthorizedGPURefundsHeldDispatchOnly(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		for i, route := range []session.Route{session.Modulate, session.GPU} {
			key := addFundedChunk(t, s, a, 100+float64(i)*5000, route, session.PlatformFunded).Key
			claims, claimErr := s.Claim(ctx, route, 1, 10, time.Minute)
			if claimErr != nil || len(claims) != 1 {
				t.Fatalf("claim = %+v, %v", claims, claimErr)
			}
			token := claims[0].Reservation()
			if changed, err := s.DeferAuthorizedGPU(ctx, a, key, token, 0); err != nil || changed {
				t.Fatalf("ungranted defer = %t, %v", changed, err)
			}
			if granted, err := s.Authorize(ctx, a, key, token); err != nil || !granted {
				t.Fatalf("authorize = %t, %v", granted, err)
			}
			if changed, err := s.Release(ctx, a, key, token, 0); err != nil || changed {
				t.Fatalf("released authorized %s = %t, %v", route, changed, err)
			}
			if route != session.GPU {
				if changed, err := s.DeferAuthorizedGPU(ctx, a, key, token, 0); err != nil || changed {
					t.Fatalf("vendor defer = %t, %v", changed, err)
				}
				continue
			}
			holdEntitlement(t, s, true)
			if allowed, err := s.RecheckGPU(ctx, a, key, token); err != nil || allowed {
				t.Fatalf("held recheck = %t, %v", allowed, err)
			}
			if changed, err := s.DeferAuthorizedGPU(ctx, a, key, token, time.Minute); err != nil || !changed {
				t.Fatalf("held defer = %t, %v", changed, err)
			}
			holdEntitlement(t, s, false)
			if early, err := s.ClaimGPU(ctx, 1, 1, 10, time.Minute, 1); err != nil || len(early) != 0 {
				t.Fatalf("early claim = %+v, %v", early, err)
			}
			if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET ready_at=statement_timestamp() WHERE chunk_key=$1", key); err != nil {
				return err
			}
			retry, err := s.ClaimGPU(ctx, 1, 1, 10, time.Minute, 1)
			if err != nil || len(retry) != 1 || retry[0].Attempt != 1 || retry[0].Reservation() == token || retry[0].Chunk.Key != key {
				t.Fatalf("retry = %+v, %v", retry, err)
			}
			if allowed, err := s.Authorize(ctx, a, key, retry[0].Reservation()); err != nil || !allowed {
				t.Fatalf("new grant = %t, %v", allowed, err)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if seconds, calls := ownerUsage(t, s); seconds != 0 || calls != 0 {
		t.Fatalf("defer metered %v seconds and %d calls", seconds, calls)
	}
}
