package paymentstailstore_test

import (
	"net/http"
	"testing"
)

func TestCancelAfterReactivationInSamePeriod(t *testing.T) {
	s := setup(t)
	project := func(revision string, scheduled bool) {
		t.Helper()
		_, err := s.b.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{
			"stripe_renewal_state": map[string]any{
				"subscription_id": "sub_1", "revision": revision, "cancel_at_period_end": scheduled,
			},
			"subscription": map[string]any{
				"stripe_subscription_id": "sub_1", "plan": "unlimited_v2",
				"current_period_end": 1900000000, "cancel_at_period_end": scheduled,
			},
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	cancel := example{"DELETE", "/v1/payments/subscription", "", "cancelled"}
	project("active", false)
	s.check(t, cancel, 200)
	s.check(t, cancel, 200)
	if len(s.f.cancelKeys) != 1 {
		t.Fatal("initial retry did not replay its receipt")
	}
	project("cancelled", true)
	project("reactivated", false)
	s.check(t, cancel, 200)
	s.check(t, cancel, 200)
	if keys := s.f.cancelKeys; len(keys) != 2 || keys[0] == keys[1] {
		t.Fatal("expected one distinct provider operation per renewal generation")
	}
}

func TestPlayRedeliveryAfterTransientFailure(t *testing.T) {
	for _, status := range []int{408, 429, 503} {
		t.Run(http.StatusText(status), func(t *testing.T) {
			s := setup(t)
			s.f.noticeFailure = status
			x := examples()[rtdnCase]
			x.body = pushBody(t)
			x.want = "provider refusal"
			s.check(t, x, 503)
			x.want = examples()[rtdnCase].want
			s.check(t, x, 200)
			s.check(t, x, 200)
			if got := s.f.notice.Load(); got != 2 {
				t.Fatalf("provider calls = %d, want failure and one success", got)
			}
		})
	}
}

func TestPlayPermanentRefusalReplays(t *testing.T) {
	s := setup(t)
	s.f.noticeFailure = 400
	x := examples()[rtdnCase]
	x.body, x.want = pushBody(t), "provider refusal"
	s.check(t, x, 200)
	s.check(t, x, 200)
	if s.f.notice.Load() != 1 {
		t.Fatal("permanent refusal was retried")
	}
}

func TestMissingRedisDoesNotLeaseMonthlySwitch(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	redis := s.store.Redis
	s.store.Redis = nil
	x := examples()[monthlyCase]
	x.want = "unavailable"
	s.check(t, x, 503)
	s.store.Redis = redis
	s.check(t, examples()[monthlyCase], 200)
	// A completed receipt needs no new lease, even if Redis goes away.
	s.store.Redis = nil
	s.check(t, examples()[monthlyCase], 200)
	if s.f.monthly.Load() != 1 {
		t.Fatal("expected one monthly switch")
	}
}
