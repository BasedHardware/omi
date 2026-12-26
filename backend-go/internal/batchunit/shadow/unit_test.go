package shadow

import (
	"math"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
)

func validJob(id string) PythonJob {
	return PythonJob{
		Exists: true, SegmentID: id, OwnerID: "owner", Route: "provider",
		CaptureAt: 1_750_000_000.1234567, DurationSeconds: 1.25,
	}
}

func TestPlanUsesLedgerIdentityCaptureAndFrozenRoute(t *testing.T) {
	t.Parallel()
	first, second := validJob("a"), validJob("b")
	second.Route = "parakeet"
	got, incomplete := Plan(LedgerRow{SegmentIDs: []string{"a", "b"}}, []PythonJob{second, first})
	want := []batchunit.Unit{
		{ID: "a", Source: batchunit.Source{Ref: "py:a"}, OrderAt: time.Unix(1_750_000_000, 123_457_000).UTC(),
			AudioDuration: 1250 * time.Millisecond, Route: batchunit.Provider},
		{ID: "b", Source: batchunit.Source{Ref: "py:b"}, OrderAt: time.Unix(1_750_000_000, 123_457_000).UTC(),
			AudioDuration: 1250 * time.Millisecond, Route: batchunit.Parakeet},
	}
	if len(incomplete) != 0 || !slices.Equal(got, want) {
		t.Fatalf("units = %+v, incomplete = %+v", got, incomplete)
	}
}

func TestPlanNeverDefaultsMissingOrInvalidInputs(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name, field string
		edit        func(*PythonJob)
	}{
		{"absent job", "job", func(j *PythonJob) { j.Exists = false }},
		{"missing owner", "owner_id", func(j *PythonJob) { j.OwnerID = "" }},
		{"missing capture", "capture_at", func(j *PythonJob) { j.CaptureAt = 0 }},
		{"invalid capture", "capture_at", func(j *PythonJob) { j.CaptureAt = math.NaN() }},
		{"missing duration", "duration_seconds", func(j *PythonJob) { j.DurationSeconds = 0 }},
		{"invalid duration", "duration_seconds", func(j *PythonJob) { j.DurationSeconds = math.Inf(1) }},
		{"missing route", "stt_route", func(j *PythonJob) { j.Route = "" }},
		{"unknown route", "stt_route", func(j *PythonJob) { j.Route = "unknown" }},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			job := validJob("seg")
			tc.edit(&job)
			units, incomplete := Plan(LedgerRow{SegmentIDs: []string{"seg"}}, []PythonJob{job})
			if len(units) != 0 || !slices.Equal(incomplete, []Incomplete{{"seg", tc.field}}) {
				t.Fatalf("units = %+v, incomplete = %+v", units, incomplete)
			}
		})
	}
}

func TestPlanReportsMissingSegmentIDs(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, field string
		ids         []string
	}{
		{"missing ledger segment list", "segment_ids", nil},
		{"empty segment id", "segment_id", []string{""}},
		{"job absent from lookup", "job", []string{"absent"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			units, incomplete := Plan(LedgerRow{SegmentIDs: tc.ids}, nil)
			if len(units) != 0 || len(incomplete) != 1 || incomplete[0].Field != tc.field {
				t.Fatalf("units = %+v, incomplete = %+v", units, incomplete)
			}
		})
	}
}
