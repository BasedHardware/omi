package redisx_test

import (
	"os"
	"testing"
	"time"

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
