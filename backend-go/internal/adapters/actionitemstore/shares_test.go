package actionitemstore_test

import (
	"slices"
	"testing"
	"time"
)

func TestAcceptedMembershipOutlivesRetryClaim(t *testing.T) {
	t.Parallel()
	b := open(t)
	token, err := b.store.PutShare(t.Context(), b.call, "Sam", []string{"t1"})
	if err != nil {
		t.Fatal(err)
	}
	if first, err := b.store.AcceptShare(t.Context(), b.call, token); err != nil || !first {
		t.Fatalf("initial accept: first = %v, err = %v", first, err)
	}
	accepted := "task_share:" + token + ":accepted"
	members, memberErr := b.redis.SMembers(t.Context(), accepted)
	if memberErr != nil || !slices.Equal(members, []string{b.uid}) {
		t.Fatalf("accepted members = %v, err = %v", members, memberErr)
	}
	setTTL, _, setExpires, ttlErr := b.redis.TTL(t.Context(), accepted)
	if ttlErr != nil || !setExpires || setTTL > 30*24*time.Hour || setTTL < 30*24*time.Hour-time.Minute {
		t.Fatalf("accepted set TTL = %v, err = %v, want thirty days", setTTL, ttlErr)
	}
	// Simulate expiry of the lost-reply token without waiting a minute.
	if n, err := b.redis.Del(t.Context(), accepted+":claim:"+b.uid); err != nil || n != 1 {
		t.Fatalf("remove claim: deleted %d, err = %v", n, err)
	}
	if first, err := b.store.AcceptShare(t.Context(), b.call, token); err != nil || first {
		t.Fatalf("accept after claim expiry: first = %v, err = %v", first, err)
	}
}
