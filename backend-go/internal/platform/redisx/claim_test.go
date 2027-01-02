package redisx_test

import (
	"context"
	"os"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestAClaimWhoseReplyWasLostIsHeldByItsCaller(t *testing.T) {
	key := redistest.Unique(t, "claim")
	client, lost := redistest.Lossy(t, os.Getenv, key)
	if held, err := client.Claim(t.Context(), key, "mine", time.Minute); err != nil || !held || lost() != 1 {
		t.Fatalf("claim = %t, %v after %d lost replies", held, err, lost())
	}
	if held, err := client.Claim(t.Context(), key, "other", time.Minute); err != nil || held {
		t.Fatalf("a second claim = %t, %v", held, err)
	}
}

func TestALostReplyDoesNotTakeAHeldClaim(t *testing.T) {
	key := redistest.Unique(t, "claim")
	if held, err := redistest.Open(t, os.Getenv).Claim(t.Context(), key, "holder", time.Minute); err != nil || !held {
		t.Fatalf("claim = %t, %v", held, err)
	}
	client, lost := redistest.Lossy(t, os.Getenv, key)
	if held, err := client.Claim(t.Context(), key, "mine", time.Minute); err != nil || held || lost() != 1 {
		t.Fatalf("claim = %t, %v after %d lost replies", held, err, lost())
	}
}

func TestAMemberWhoseReplyWasLostIsStillTheFirst(t *testing.T) {
	key := redistest.Unique(t, "members")
	client, lost := redistest.Lossy(t, os.Getenv, key)
	if first, err := client.ClaimMember(t.Context(), key, "u", time.Minute); err != nil || !first || lost() != 1 {
		t.Fatalf("claim = %t, %v after %d lost replies", first, err, lost())
	}
	if first, err := client.ClaimMember(t.Context(), key, "u", time.Minute); err != nil || first {
		t.Fatalf("a second claim = %t, %v", first, err)
	}
	if left, exists, _, err := client.TTL(t.Context(), key); err != nil || !exists || left <= 0 {
		t.Fatalf("time to live %v, %t, %v", left, exists, err)
	}
}

// onlyOneWins claims the member from many callers at once: one must win and the rest must not.
func onlyOneWins(t *testing.T, client *redisx.Client, key string) {
	t.Helper()
	var winners atomic.Int32
	var group sync.WaitGroup
	for range 12 {
		group.Go(func() {
			first, err := client.ClaimMember(t.Context(), key, "u", 30*24*time.Hour)
			if err != nil {
				t.Error(err)
			}
			if first {
				winners.Add(1)
			}
		})
	}
	group.Wait()
	if winners.Load() != 1 {
		t.Fatalf("%d callers won the member", winners.Load())
	}
}

// Both claims were applied and both replies were lost, so the call cannot say that it won.
func TestAMemberWhoseRepliesWereAllLostCanBeClaimedAgain(t *testing.T) {
	for _, tc := range []struct {
		name, match string
		times       int
	}{
		{"both claim replies", "SADD", 2},
		{"both claim replies and the first release reply", ":claim:", 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			key := redistest.Unique(t, "members")
			client, lost := redistest.LossyTimes(t, os.Getenv, tc.match, tc.times)
			if first, err := client.ClaimMember(t.Context(), key, "u", 30*24*time.Hour); err == nil || first || lost() != tc.times {
				t.Fatalf("claim = %t, %v after %d lost replies", first, err, lost())
			}
			onlyOneWins(t, client, key)
		})
	}
}

// The request ends while its claim is on the wire: the retry cannot run, the release must.
func TestAMemberClaimedByACancelledRequestCanBeClaimedAgain(t *testing.T) {
	key := redistest.Unique(t, "members")
	client, lost := redistest.Lossy(t, os.Getenv, key)
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	if first, err := client.ClaimMember(ctx, key, "u", 30*24*time.Hour); err == nil || first || lost() != 1 {
		t.Fatalf("claim = %t, %v after %d lost replies", first, err, lost())
	}
	onlyOneWins(t, client, key)
}

func TestAnUnknownOutcomeDoesNotReleaseAnotherCallersMember(t *testing.T) {
	key := redistest.Unique(t, "members")
	direct := redistest.Open(t, os.Getenv)
	if first, err := direct.ClaimMember(t.Context(), key, "u", time.Minute); err != nil || !first {
		t.Fatalf("claim = %t, %v", first, err)
	}
	client, lost := redistest.LossyTimes(t, os.Getenv, "SADD", 2)
	if first, err := client.ClaimMember(t.Context(), key, "u", time.Minute); err == nil || first || lost() != 2 {
		t.Fatalf("claim = %t, %v after %d lost replies", first, err, lost())
	}
	if first, err := direct.ClaimMember(t.Context(), key, "u", time.Minute); err != nil || first {
		t.Fatalf("the holder's member was released: %t, %v", first, err)
	}
}

// A claim the server reads only after its release must not take the member.
func TestAClaimThatArrivesAfterItsReleaseIsRefused(t *testing.T) {
	key := redistest.Unique(t, "members")
	client := redistest.Open(t, os.Getenv)
	run := func(script string, want int64) {
		t.Helper()
		got, err := client.Do(t.Context(), "EVAL", script, "2", key, key+":claim:u", "u", "late", "60")
		if err != nil || got.Int != want {
			t.Fatalf("got %d, %v; want %d", got.Int, err, want)
		}
	}
	run(redisx.ReleaseMemberScript, 1)
	run(redisx.ClaimMemberScript, 0)
	onlyOneWins(t, client, key)
	run(redisx.ReleaseMemberScript, 0)
	run(redisx.ClaimMemberScript, 0)
}
