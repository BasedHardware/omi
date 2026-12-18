package rules

import (
	"testing"
	"time"
)

func TestComputeHeldExpiryRetainsCorrectCause(t *testing.T) {
	t.Parallel()
	now := time.Unix(6_000_000, 0)
	zero, tomorrow := time.Time{}, now.Add(24*time.Hour)
	for _, tc := range []struct {
		name           string
		edit           func(*ComputeHeldRow)
		enabled        bool
		stageExpiry    bool
		cause          ComputeDeadCause
		stamp, pending bool
	}{
		{"flag off", func(*ComputeHeldRow) {}, false, true, "", false, false},
		{"legacy hold gets full window", func(r *ComputeHeldRow) { r.HeldDeadline = nil }, true, false, "", true, false},
		{"malformed deadline is not permission", func(r *ComputeHeldRow) { r.HeldDeadline = &zero }, true, false, "", false, false},
		{"dormant expires at boundary", func(*ComputeHeldRow) {}, true, false, DeadDormantGPU, false, true},
		{"future deadline remains held", func(r *ComputeHeldRow) { r.HeldDeadline = &tomorrow }, true, false, "", false, false},
		{"staging takes precedence", func(*ComputeHeldRow) {}, true, true, DeadStagingInput, false, true},
		{"staging one instant early", func(r *ComputeHeldRow) {
			r.StagedAt, r.HeldDeadline = r.StagedAt.Add(time.Nanosecond), &tomorrow
		}, true, true, "", false, false},
		{"kept staging never expires by age", func(r *ComputeHeldRow) {
			r.AgeDeleted, r.HeldDeadline = false, &tomorrow
		}, true, true, "", false, false},
		{"kept allowance staging never expires by age", func(r *ComputeHeldRow) {
			r.State, r.InputLeg, r.AllowanceStaging, r.AgeDeleted = ExpiredUnfunded, StagingAllowance, true, false
		}, true, true, "", false, false},
		{"active intent is not dormant", func(r *ComputeHeldRow) { r.DormantGPU = false }, true, true, "", false, false},
		{"ambiguous paid always held", func(r *ComputeHeldRow) { r.AmbiguousPaid = true }, true, true, "", false, false},
		{"privacy revocation wins", func(r *ComputeHeldRow) { r.PrivacyRevoked = true }, true, true, "", false, false},
		{"allowance staging has no merge edge", func(r *ComputeHeldRow) {
			r.State, r.InputLeg, r.AllowanceStaging = ExpiredUnfunded, StagingAllowance, true
		}, true, true, DeadStagingInput, false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			row := ComputeHeldRow{
				State: Held, InputLeg: StagingGPU, AuthorityChecked: true, DormantGPU: true,
				AgeDeleted: true, HeldDeadline: &now, StagedAt: now.Add(-ComputeInputWindow),
			}
			tc.edit(&row)
			got := DecideHeldExpiry(row, now, tc.enabled, tc.stageExpiry)
			if got.Cause != tc.cause || got.MergePending != tc.pending || (got.StampDeadlineAt != nil) != tc.stamp {
				t.Fatalf("expiry decision = %+v, want cause %q stamp=%v pending=%v", got, tc.cause, tc.stamp, tc.pending)
			}
			if tc.stamp && !got.StampDeadlineAt.Equal(now.Add(7*24*time.Hour)) {
				t.Errorf("legacy stamp = %v", got.StampDeadlineAt)
			}
		})
	}
}

func TestComputeRedriveRequiresExactCauseAndAuthority(t *testing.T) {
	t.Parallel()
	midnight := time.Unix(86_400, 0)
	for _, tc := range []struct {
		name   string
		cause  ComputeDeadCause
		action ComputeRedriveAction
		edit   func(*ComputeHeldRow, *ComputeRedriveRequest)
		want   bool
	}{
		{"legacy record only", DeadRecordBarrier, RedriveRecordBarrier, nil, true},
		{"admission record", DeadRecordAdmission, RedriveRecordBarrier, nil, true},
		{"record route refuses dormant GPU", DeadDormantGPU, RedriveRecordBarrier, nil, false},
		{"GPU route refuses record", DeadRecordBarrier, RedriveDormantGPU, nil, false},
		{"nightly dormant from yesterday", DeadDormantGPU, RedriveNightlyGPU, nil, true},
		{"nightly dormant expired today", DeadDormantGPU, RedriveNightlyGPU, func(r *ComputeHeldRow, _ *ComputeRedriveRequest) {
			r.HeldExpiredAt = midnight
		}, false},
		{"nightly refuses corrupt retained digest", DeadDormantGPU, RedriveNightlyGPU, func(r *ComputeHeldRow, _ *ComputeRedriveRequest) {
			r.RetainedDigestChanged = true
		}, false},
		{"nightly never restores staging expiry", DeadStagingInput, RedriveNightlyGPU, nil, false},
		{"operator repair restores staging", DeadStagingInput, RedriveStagingGPU, nil, true},
		{"staging needs exact replacement proof", DeadStagingInput, RedriveStagingGPU, func(_ *ComputeHeldRow, r *ComputeRedriveRequest) {
			r.StagingRepairChecked = false
		}, false},
		{"staging grant cannot restore GPU hold", DeadStagingInput, RedriveStagingGrant, nil, false},
		{"staging allowance needs entitlement", DeadStagingInput, RedriveStagingGrant, func(r *ComputeHeldRow, _ *ComputeRedriveRequest) {
			r.InputLeg, r.AllowanceStaging = StagingAllowance, true
		}, true},
		{"privacy wins even for exact record cause", DeadRecordBarrier, RedriveRecordBarrier, func(r *ComputeHeldRow, _ *ComputeRedriveRequest) {
			r.PrivacyRevoked = true
		}, false},
		{"missing ownership refuses", DeadRecordBarrier, RedriveRecordBarrier, func(r *ComputeHeldRow, _ *ComputeRedriveRequest) {
			r.AuthorityChecked = false
		}, false},
		{"ambiguous paid attempt cannot redrive", DeadDormantGPU, RedriveDormantGPU, func(r *ComputeHeldRow, _ *ComputeRedriveRequest) {
			r.AmbiguousPaid = true
		}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			row := ComputeHeldRow{
				State: Dead, Cause: tc.cause, HeldExpiredAt: midnight.Add(-time.Second), InputLeg: StagingGPU,
				AuthorityChecked: true, DormantGPU: true,
			}
			request := ComputeRedriveRequest{
				Action: tc.action, NightlyBefore: midnight, StagingRepairChecked: true, AllowanceAuthorized: true,
			}
			if tc.edit != nil {
				tc.edit(&row, &request)
			}
			if got := CanRedriveCompute(row, request); got != tc.want {
				t.Fatalf("allowed = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestRecordAdmissionExpiry(t *testing.T) {
	t.Parallel()
	now := time.Unix(10_000, 0)
	enqueued := now.Add(-30 * time.Minute)
	for _, tc := range []struct {
		name                       string
		enqueued                   time.Time
		deadline                   *time.Time
		enabled, canStamp, partial bool
		cause                      ComputeDeadCause
		stamp                      time.Time
	}{
		{"enqueue window", enqueued, nil, true, true, false, "", enqueued.Add(time.Hour)},
		{"partial failure window", enqueued, nil, true, true, true, "", now.Add(time.Hour)},
		{"aged before first attempt", now.Add(-time.Hour), nil, true, false, false, DeadRecordAdmission, now},
		{"due at deadline", enqueued, &now, true, false, false, DeadRecordAdmission, time.Time{}},
		{"no attempt to base a deadline on", enqueued, nil, true, false, false, "", time.Time{}},
		{"flag off", enqueued, &now, false, true, false, "", time.Time{}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := RecordAdmissionExpiry(now, tc.enqueued, tc.deadline, tc.enabled, tc.canStamp, tc.partial)
			if got.Cause != tc.cause || got.MergePending || (got.StampDeadlineAt == nil) != tc.stamp.IsZero() {
				t.Fatalf("record expiry = %+v, want %q stamp=%v", got, tc.cause, tc.stamp)
			}
			if got.StampDeadlineAt != nil && !got.StampDeadlineAt.Equal(tc.stamp) {
				t.Errorf("record deadline = %v, want %v", got.StampDeadlineAt, tc.stamp)
			}
		})
	}
}
