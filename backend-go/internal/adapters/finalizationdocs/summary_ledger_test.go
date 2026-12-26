package finalizationdocs

import (
	"math"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func TestRichSummaryLedgerKeepsTrustedEndAndAdmissionClocks(t *testing.T) {
	t.Parallel()
	const ttl = 26 * time.Hour
	current := document{
		"stage": "transcribed", "revision": int64(6), "admitted_at": float64(40), "created_at": float64(50),
		"end_at": float64(60), "end_type": "user_initiated", "end_observed_at": float64(70),
	}
	sample := time.Unix(99, 0).UTC()
	next := planRichSummaryLedger(current, "owner", 7, func() time.Time {
		sample = sample.Add(time.Second)
		return sample
	}, ttl)
	for _, key := range []string{"admitted_at", "created_at", "end_at", "end_type", "end_observed_at"} {
		if next[key] != current[key] {
			t.Errorf("%s = %v, want %v", key, next[key], current[key])
		}
	}
	for key, want := range map[string]float64{
		"home_ready_at": 100, "episode_done_at": 101, "entered_at": 101, "updated_at": 101,
	} {
		if next[key] != want {
			t.Errorf("%s = %v, want %v", key, next[key], want)
		}
	}
	if next["expires_at"] != time.Unix(101, 0).UTC().Add(ttl) {
		t.Errorf("expiry is not anchored to the terminal transition: %v", next["expires_at"])
	}
}

func TestRichSummaryLedgerContinuesAfterDuplicateOrStaleNoted(t *testing.T) {
	t.Parallel()
	const ttl = 26 * time.Hour
	now := time.Unix(200, 0).UTC()
	for _, revision := range []int64{7, 6} {
		calls := 0
		current := document{
			"stage": "noted", "revision": int64(7), "home_ready_at": float64(100),
			"transitions": []any{document{"stage": "noted", "at": float64(100), "revision": int64(7)}},
		}
		next := planRichSummaryLedger(current, "owner", revision, func() time.Time {
			calls++
			return now
		}, ttl)
		if calls != 1 || next["stage"] != "done" || next["revision"] != int64(8) ||
			next["home_ready_at"] != float64(100) || next["episode_done_at"] != float64(200) ||
			len(field[[]any](next, "transitions")) != 2 {
			t.Fatalf("revision %d: unexpected ledger %v (%d clock samples)", revision, next, calls)
		}
	}
}

func TestRichSummaryLedgerRespectsTerminalRevision(t *testing.T) {
	t.Parallel()
	const ttl = 26 * time.Hour
	now := func() time.Time { return time.Unix(200, 0).UTC() }
	for _, row := range []document{
		{"stage": "noise", "revision": int64(8), "terminal": true},
		{"stage": "done", "revision": int64(7), "terminal": true},
		{"stage": "failed:provider", "revision": int64(6), "terminal": true},
	} {
		if next := planRichSummaryLedger(row, "owner", 7, now, ttl); next != nil {
			t.Fatalf("unexpected reopen from %v: %v", row, next)
		}
	}
	noise := document{"stage": "noise", "revision": int64(7), "terminal": true}
	next := planRichSummaryLedger(noise, "owner", 8, now, ttl)
	if next["stage"] != "done" || next["revision"] != int64(9) || next["terminal_reason"] != "done" {
		t.Fatalf("later summary did not reopen noise: %v", next)
	}
}

func TestLedgerExpiryUsesPythonTimestampPrecision(t *testing.T) {
	t.Parallel()
	const ttl = 26 * time.Hour
	// Firestore truncates fractions of microseconds. Python's timestamp
	// constructor rounds them first, including carries into the next second.
	now := time.Unix(1_767_225_600, 999_999_800).UTC()
	next := planNoiseLedger(nil, "owner", 7, now, ttl)
	if want := now.Truncate(time.Second).Add(time.Second + ttl); next["expires_at"] != want {
		t.Fatalf("expires_at = %v, want %v", next["expires_at"], want)
	}
}

func TestLedgerTransitionNormalizesStoredClockTypes(t *testing.T) {
	t.Parallel()
	const ttl = 26 * time.Hour
	now := time.Unix(200, 0).UTC()
	current := document{
		"stage": "noted", "revision": int64(7), "home_ready_at": time.Unix(100, 123_456_000).UTC(),
		"end_at": time.Unix(40, 0).UTC(), "last_speech_at": int64(30),
		"end_observed_at": math.Inf(1), "quiet_due_at": true, "speech_seconds": int64(-1),
	}
	got := planRichSummaryLedger(current, "owner", 7, func() time.Time { return now }, ttl)
	for key, want := range map[string]any{
		"home_ready_at": float64(100.123456), "end_at": float64(40), "last_speech_at": float64(30),
		"end_observed_at": nil, "quiet_due_at": nil, "speech_seconds": nil,
	} {
		if got[key] != want {
			t.Errorf("%s = %v, want %v", key, got[key], want)
		}
	}
}

func TestSummaryLedgerRejectsUnboundSourceVersion(t *testing.T) {
	t.Parallel()
	claim := finalization.Claim{Intent: finalization.Intent{JobID: "job", OwnerEpoch: 1, Revision: 2}}
	source := boundSnapshot{
		row:     document{foldedCustodyField: document{}},
		version: time.Unix(200, 0),
	}
	proof := map[string]any{
		"source_revision": time.Unix(100, 0).UnixMicro(), "sync_content_revision": int64(3),
		"job_id": "job", "finalization_revision": int64(2),
	}
	job := document{"summary_ledger_source": proof}
	if got := summaryLedgerSourceRevision(job, source, claim, 3, time.Time{}); got != proof["source_revision"] {
		t.Fatalf("source revision = %d, want %v", got, proof["source_revision"])
	}
	if got := summaryLedgerSourceRevision(job, source, claim, 4, time.Time{}); got != 0 {
		t.Fatalf("source revision after sync append = %d, want 0", got)
	}
	proof["source_revision"] = source.version.UnixMicro() + 1
	if got := summaryLedgerSourceRevision(job, source, claim, 3, time.Time{}); got != 0 {
		t.Fatalf("future source revision = %d, want 0", got)
	}
}
