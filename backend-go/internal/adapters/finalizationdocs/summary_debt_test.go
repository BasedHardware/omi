package finalizationdocs

import (
	"math"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
)

func repairableSummaryRow() document {
	return document{
		"status":                   string(rules.Completed),
		"summary_title_provenance": "server_minimum",
		"data_protection_level":    "enhanced",
	}
}

// TestBackfillSummaryDebtGate locks the map that CanRepairSummary reads.
// privateCloudAuthority is not covered here: it needs a Firestore transaction.
func TestBackfillSummaryDebtGate(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		mutate func(document)
		flag   func(rules.SummaryDebt) bool
		repair bool
	}{
		{name: "completed server minimum with no blockers can repair", repair: true},
		{name: "incomplete status cannot repair", mutate: func(row document) { row["status"] = string(rules.Processing) }, flag: func(d rules.SummaryDebt) bool { return !d.Complete }},
		{name: "deleted cannot repair", mutate: func(row document) { row["deleted"] = true }, flag: func(d rules.SummaryDebt) bool { return d.Deleted }},
		{name: "is_deleted cannot repair", mutate: func(row document) { row["is_deleted"] = true }, flag: func(d rules.SummaryDebt) bool { return d.Deleted }},
		{name: "merged-into cannot repair", mutate: func(row document) { row["sync_merged_into"] = "other" }, flag: func(d rules.SummaryDebt) bool { return d.Deleted }},
		{name: "discarded cannot repair", mutate: func(row document) { row["discarded"] = true }, flag: func(d rules.SummaryDebt) bool { return d.Discarded }},
		{name: "private protection cannot repair", mutate: func(row document) { row["data_protection_level"] = "private" }, flag: func(d rules.SummaryDebt) bool { return d.Protected }},
		{name: "uppercase standard is protected", mutate: func(row document) { row["data_protection_level"] = "STANDARD" }, flag: func(d rules.SummaryDebt) bool { return d.Protected }},
		{name: "missing protection is not protected", mutate: func(row document) { delete(row, "data_protection_level") }, flag: func(d rules.SummaryDebt) bool { return !d.Protected }, repair: true},
		{name: "deferred is local-only", mutate: func(row document) { row["deferred"] = true }, flag: func(d rules.SummaryDebt) bool { return d.LocalOnly }},
		{name: "locked is local-only", mutate: func(row document) { row["is_locked"] = true }, flag: func(d rules.SummaryDebt) bool { return d.LocalOnly }},
		{name: "local pending is local-only", mutate: func(row document) { row["processing_state"] = "local_pending" }, flag: func(d rules.SummaryDebt) bool { return d.LocalOnly }},
		{name: "terminal no derived effects is local-only", mutate: func(row document) { row["terminal_no_derived_effects"] = true }, flag: func(d rules.SummaryDebt) bool { return d.LocalOnly }},
		{name: "client processing is local-only", mutate: func(row document) { row["client_processing"] = true }, flag: func(d rules.SummaryDebt) bool { return d.LocalOnly }},
		{name: "user title is manual", mutate: func(row document) { row["user_title"] = "mine" }, flag: func(d rules.SummaryDebt) bool { return d.Manual }},
		{name: "user overview is manual", mutate: func(row document) { row["user_overview"] = "mine" }, flag: func(d rules.SummaryDebt) bool { return d.Manual }},
		{name: "historical tier cannot repair", mutate: func(row document) { row["processing_tier"] = "historical" }, flag: func(d rules.SummaryDebt) bool { return d.Historical }},
		{name: "intentional short cannot repair", mutate: func(row document) {
			row["structured"] = map[string]any{"title_provenance": "server_minimum"}
			row["relevance_decision"] = map[string]any{"verdict": "keep", "decided_by": "rule", "reason": "content_below_floor"}
		}, flag: func(d rules.SummaryDebt) bool { return d.IntentionalShort }},
		{name: "intentional short missing decided_by is not short", mutate: func(row document) {
			row["structured"] = map[string]any{"title_provenance": "server_minimum"}
			row["relevance_decision"] = map[string]any{"verdict": "keep", "reason": "content_below_floor"}
		}, flag: func(d rules.SummaryDebt) bool { return !d.IntentionalShort }, repair: true},
		{name: "summary completed at counts as output", mutate: func(row document) { row["summary_completed_at"] = int64(1) }, flag: func(d rules.SummaryDebt) bool { return d.HasSummary }},
		{name: "summary output present counts as output", mutate: func(row document) { row["summary_output_present"] = true }, flag: func(d rules.SummaryDebt) bool { return d.HasSummary }},
		{name: "nonblank overview counts as output", mutate: func(row document) {
			row["structured"] = map[string]any{"overview": "gist"}
		}, flag: func(d rules.SummaryDebt) bool { return d.HasSummary }},
		{name: "whitespace overview and blank section do not count", mutate: func(row document) {
			row["structured"] = map[string]any{"overview": " \n", "sections": []any{map[string]any{"body_markdown": "  "}}}
		}, flag: func(d rules.SummaryDebt) bool { return !d.HasSummary }, repair: true},
		{name: "section body counts as output", mutate: func(row document) {
			row["structured"] = map[string]any{"sections": []any{map[string]any{"body_markdown": "kept"}}}
		}, flag: func(d rules.SummaryDebt) bool { return d.HasSummary }},
		{name: "empty output exhausted is blocked", mutate: func(row document) { row["summary_blocked_reason"] = "empty_output_exhausted" }, flag: func(d rules.SummaryDebt) bool { return d.EmptyBlocked }},
		{name: "lifetime empty output is blocked", mutate: func(row document) { row["summary_blocked_reason"] = "empty_output_lifetime_exhausted" }, flag: func(d rules.SummaryDebt) bool { return d.EmptyBlocked }},
		{name: "other block reason is not empty-blocked", mutate: func(row document) { row["summary_blocked_reason"] = "blocked_byok" }, flag: func(d rules.SummaryDebt) bool { return !d.EmptyBlocked }, repair: true},
		{name: "non server provenance is not a minimum", mutate: func(row document) { row["summary_title_provenance"] = "client" }, flag: func(d rules.SummaryDebt) bool { return !d.ServerMinimum }},
		{name: "blocked_byok status is finalizer-owned", mutate: func(row document) { row["finalization_status"] = blocked }, flag: func(d rules.SummaryDebt) bool { return d.FinalizerOwns }},
		{name: "bare blocked status is not finalizer-owned", mutate: func(row document) { row["finalization_status"] = "blocked" }, flag: func(d rules.SummaryDebt) bool { return !d.FinalizerOwns }, repair: true},
		{name: "job id with a slash is finalizer-owned", mutate: func(row document) { row["finalization_job_id"] = "a/b" }, flag: func(d rules.SummaryDebt) bool { return d.FinalizerOwns }},
		{name: "job id without projection proof is finalizer-owned", mutate: func(row document) { row["finalization_job_id"] = "job" }, flag: func(d rules.SummaryDebt) bool { return d.FinalizerOwns }},
		{name: "matching batch projection is not finalizer-owned", mutate: func(row document) {
			row["finalization_job_id"] = "job"
			row["finalization_revision"] = int64(3)
			row["record_lane_owner"] = "batch_live_v1"
			row["record_projection_revision"] = int64(1)
			row["summary_projection_finalization"] = map[string]any{"job_id": "job", "revision": int64(3)}
		}, flag: func(d rules.SummaryDebt) bool { return !d.FinalizerOwns }, repair: true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			row := repairableSummaryRow()
			if tc.mutate != nil {
				tc.mutate(row)
			}
			debt := summaryDebt(row)
			if got := rules.CanRepairSummary(debt); got != tc.repair {
				t.Fatalf("CanRepairSummary(%+v) = %v, want %v", debt, got, tc.repair)
			}
			if tc.flag != nil && !tc.flag(debt) {
				t.Fatalf("debt flag not set: %+v", debt)
			}
		})
	}
}

func TestBackfillSummarySecondsAndEarliest(t *testing.T) {
	t.Parallel()
	stamp := time.Unix(1_700_000_000, 0).UTC()
	cases := []struct {
		name string
		raw  any
		want time.Time
	}{
		{name: "missing", want: time.Time{}},
		{name: "zero float", raw: float64(0)},
		{name: "negative", raw: float64(-1)},
		{name: "nan", raw: math.NaN()},
		{name: "above year 9999", raw: float64(253402300799 + 1)},
		{name: "year 9999 boundary kept", raw: float64(253402300799), want: time.Unix(253402300799, 0).UTC()},
		{name: "int64 unix", raw: int64(stamp.Unix()), want: stamp},
		{name: "float fraction", raw: float64(stamp.Unix()) + 0.5, want: stamp.Add(500 * time.Millisecond)},
		{name: "string is not parsed", raw: "1700000000"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			row := document{}
			if tc.raw != nil {
				row["summary_due_at"] = tc.raw
			}
			if got := seconds(row, "summary_due_at"); !got.Equal(tc.want) {
				t.Fatalf("seconds() = %v, want %v", got, tc.want)
			}
		})
	}
	if got := earliest(time.Time{}, stamp.Add(time.Second), stamp, time.Time{}); !got.Equal(stamp) {
		t.Fatalf("earliest() = %v, want %v", got, stamp)
	}
	if got := earliest(); !got.IsZero() {
		t.Fatalf("earliest() with no stamps = %v", got)
	}
	if got := firstString("", "en", "fr"); got != "en" {
		t.Fatalf("firstString() = %q", got)
	}
	if got := firstString("", ""); got != "" {
		t.Fatalf("firstString(empty) = %q", got)
	}
}

func TestFanoutSnapshotHistoricalTier(t *testing.T) {
	t.Parallel()
	if !fanoutSnapshot(document{"processing_tier": "historical"}).Historical {
		t.Fatal("historical row was not marked Historical in fanoutSnapshot")
	}
	for _, row := range []document{{}, {"processing_tier": ""}, {"processing_tier": "standard"}} {
		if fanoutSnapshot(row).Historical {
			t.Fatalf("ordinary row %v was marked Historical", row)
		}
	}
}
