package rules

import "testing"

func TestUnknownReadinessObservationFailsClosed(t *testing.T) {
	t.Parallel()
	got := Readiness(0)
	want := RedisStatus{Status: "unavailable", FailureClass: "transport"}
	if got != want {
		t.Errorf("unknown probe result = %+v, want %+v", got, want)
	}
}
