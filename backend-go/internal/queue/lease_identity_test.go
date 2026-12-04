package queue

import "testing"

func TestRunLeaseIdentity(t *testing.T) {
	t.Parallel()
	ctx, s := testStore(t)
	enqueue(t, ctx, s, demo("job", "tenant"))
	first := claim(t, ctx, s)
	token, attempt := first.LeaseIdentity()
	if token != first.Job().Token || token <= 0 || attempt != 1 {
		t.Fatalf("first claim has token %d, attempt %d", token, attempt)
	}
	due(t, ctx, s, first.Job().Key)
	second := claim(t, ctx, s)
	nextToken, nextAttempt := second.LeaseIdentity()
	if nextToken <= token || nextAttempt != 2 {
		t.Fatalf("takeover has token %d, attempt %d", nextToken, nextAttempt)
	}
	if oldToken, oldAttempt := first.LeaseIdentity(); oldToken != token || oldAttempt != attempt {
		t.Fatalf("old claim changed to token %d, attempt %d", oldToken, oldAttempt)
	}
}
