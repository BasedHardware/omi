package rules

import (
	"testing"
	"time"
)

func TestCanRepairSummaryRejectsEveryLifecycleBlock(t *testing.T) {
	t.Parallel()
	eligible := SummaryDebt{Complete: true, ServerMinimum: true}
	if !CanRepairSummary(eligible) {
		t.Fatal("complete server minimum lost debt")
	}
	blocks := []struct {
		name  string
		block func(*SummaryDebt)
	}{
		{"incomplete", func(d *SummaryDebt) { d.Complete = false }},
		{"not a server minimum", func(d *SummaryDebt) { d.ServerMinimum = false }},
		{"deleted", func(d *SummaryDebt) { d.Deleted = true }},
		{"local only", func(d *SummaryDebt) { d.LocalOnly = true }},
		{"protected", func(d *SummaryDebt) { d.Protected = true }},
		{"empty output already blocked", func(d *SummaryDebt) { d.EmptyBlocked = true }},
	}
	for _, tc := range blocks {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			debt := eligible
			tc.block(&debt)
			if CanRepairSummary(debt) {
				t.Fatal("blocked debt admitted")
			}
		})
	}
}

func TestSummaryRepairParksOnlyAgedDebtAfterTheDueGate(t *testing.T) {
	t.Parallel()
	now := time.Unix(1_700_000_000, 0).UTC()
	due := now
	aged := now.Add(-2 * time.Hour)
	fresh := now.Add(-time.Minute)
	maxAge := time.Hour
	cases := []struct {
		name                         string
		due, pending, created, lease time.Time
		maxAge                       time.Duration
		eligible, byok, seen, parked bool
		want                         SummaryAction
	}{
		{name: "ineligible", due: due, eligible: false, want: SummarySkip},
		{name: "zero due", due: time.Time{}, eligible: true, want: SummarySkip},
		{name: "due in the future", due: now.Add(time.Nanosecond), eligible: true, want: SummarySkip},
		{name: "due exactly now can proceed", due: now, eligible: true, want: SummaryWake},
		{
			name: "byok blocks before seen, parked, or lease checks",
			due:  due, lease: now.Add(time.Hour), pending: aged, maxAge: maxAge,
			eligible: true, byok: true, seen: true, parked: true, want: SummaryBlockBYOK,
		},
		{name: "already seen", due: due, eligible: true, seen: true, want: SummarySkip},
		{name: "already parked", due: due, eligible: true, parked: true, want: SummarySkip},
		{name: "live lease", due: due, lease: now.Add(time.Nanosecond), eligible: true, want: SummarySkip},
		{name: "lease equal to now is not live", due: due, lease: now, eligible: true, want: SummaryWake},
		{
			name: "pending older than max age parks",
			due:  due, pending: aged, maxAge: maxAge, eligible: true, want: SummaryPark,
		},
		{
			name: "created older than max age parks when pending is absent",
			due:  due, created: aged, maxAge: maxAge, eligible: true, want: SummaryPark,
		},
		{
			name: "pending exactly at the cutoff does not park",
			due:  due, pending: now.Add(-maxAge), maxAge: maxAge, eligible: true, want: SummaryWake,
		},
		{
			name: "zero pending and created do not park",
			due:  due, maxAge: maxAge, eligible: true, want: SummaryWake,
		},
		{
			name: "fresh pending wakes",
			due:  due, pending: fresh, created: fresh, maxAge: maxAge, eligible: true, want: SummaryWake,
		},
		{
			name: "non-positive max age disables the park gate",
			due:  due, pending: aged, created: aged, maxAge: 0, eligible: true, want: SummaryWake,
		},
		{
			name: "negative max age disables the park gate",
			due:  due, pending: aged, maxAge: -time.Hour, eligible: true, want: SummaryWake,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := SummaryRepair(now, tc.due, tc.pending, tc.created, tc.lease, tc.maxAge, tc.eligible, tc.byok, tc.seen, tc.parked)
			if got != tc.want {
				t.Fatalf("SummaryRepair() = %v, want %v", got, tc.want)
			}
		})
	}
}
