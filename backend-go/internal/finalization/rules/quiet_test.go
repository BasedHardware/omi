package rules

import (
	"math"
	"testing"
	"time"
)

func TestQuietTimeoutClampsNonFiniteAndOutOfRangeSeconds(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name    string
		seconds float64
		want    time.Duration
	}{
		{"nan becomes two minutes", math.NaN(), 120 * time.Second},
		{"positive inf becomes two minutes", math.Inf(1), 120 * time.Second},
		{"negative inf becomes two minutes", math.Inf(-1), 120 * time.Second},
		{"negative clamps to one second", -1, time.Second},
		{"zero clamps to one second", 0, time.Second},
		{"fraction below one clamps to one second", 0.999, time.Second},
		{"one second is kept", 1, time.Second},
		{"fractional seconds are kept", 1.5, 1500 * time.Millisecond},
		{"four hours is the ceiling", 14400, 14400 * time.Second},
		{"above four hours clamps", 14400.1, 14400 * time.Second},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := QuietTimeout(tc.seconds); got != tc.want {
				t.Fatalf("QuietTimeout(%v) = %v, want %v", tc.seconds, got, tc.want)
			}
		})
	}
}

func TestPlanQuietWakeRetiresUnknownObligationAndWaitsOnOpenLease(t *testing.T) {
	t.Parallel()
	now := time.Unix(1_700_000_000, 0).UTC()
	past := now.Add(-time.Hour)
	future := now.Add(2 * time.Hour)
	cases := []struct {
		name                 string
		deadline, lease      time.Time
		eligible, hasContent bool
		want                 QuietAction
		wantSuccessor        time.Time
		wantZeroSuccessor    bool
	}{
		{
			name:     "ineligible retires without a successor",
			deadline: now, lease: past, eligible: false, hasContent: true,
			want: QuietRetire, wantZeroSuccessor: true,
		},
		{
			name:     "zero deadline retires even when eligible",
			deadline: time.Time{}, lease: past, eligible: true, hasContent: true,
			want: QuietRetire, wantZeroSuccessor: true,
		},
		{
			name:     "zero lease cannot prove recording stopped",
			deadline: past, lease: time.Time{}, eligible: true, hasContent: true,
			want: QuietWait, wantSuccessor: now.Add(time.Minute),
		},
		{
			name:     "future lease waits",
			deadline: past, lease: future, eligible: true, hasContent: true,
			want: QuietWait, wantSuccessor: future,
		},
		{
			name:     "future deadline waits even if the lease expired",
			deadline: future, lease: past, eligible: true, hasContent: false,
			want: QuietWait, wantSuccessor: future,
		},
		{
			name:     "deadline equal to now is not still open",
			deadline: now, lease: past, eligible: true, hasContent: true,
			want: QuietReady, wantSuccessor: now.Add(time.Minute),
		},
		{
			name:     "lease equal to now is not still open",
			deadline: past, lease: now, eligible: true, hasContent: true,
			want: QuietReady, wantSuccessor: now.Add(time.Minute),
		},
		{
			name:     "expired lease and deadline with no content repairs and drops the successor",
			deadline: past, lease: past, eligible: true, hasContent: false,
			want: QuietRepair, wantZeroSuccessor: true,
		},
		{
			name:     "expired lease and deadline with content is ready",
			deadline: past, lease: past.Add(time.Minute), eligible: true, hasContent: true,
			want: QuietReady, wantSuccessor: now.Add(time.Minute),
		},
		{
			name:     "successor is the later of now-plus-a-minute, deadline, and lease",
			deadline: now.Add(30 * time.Second), lease: now.Add(90 * time.Second), eligible: true, hasContent: true,
			want: QuietWait, wantSuccessor: now.Add(90 * time.Second),
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, successor := PlanQuietWake(now, tc.deadline, tc.lease, tc.eligible, tc.hasContent)
			if got != tc.want {
				t.Fatalf("action = %v, want %v", got, tc.want)
			}
			if tc.wantZeroSuccessor {
				if !successor.IsZero() {
					t.Fatalf("successor = %v, want zero", successor)
				}
				return
			}
			if !successor.Equal(tc.wantSuccessor) {
				t.Fatalf("successor = %v, want %v", successor, tc.wantSuccessor)
			}
		})
	}
}
