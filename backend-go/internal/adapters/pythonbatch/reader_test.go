package pythonbatch

import (
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

var _ Reads = (*docstore.Reader)(nil)

type seedDocument func(path string, fields map[string]any) time.Time

func emulatorSource(t *testing.T) (Source, seedDocument) {
	t.Helper()
	bench := docstoretest.Open(t)
	project := strings.SplitN(bench.Raw.Collection("users").Path, "/", 3)[1]
	reader, err := docstore.OpenReader(t.Context(), docstore.Config{
		Project: project, Emulator: os.Getenv(docstoretest.HostEnv),
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := reader.Close(); err != nil {
			t.Error(err)
		}
	})
	return Source{Namespace: speechNamespace, R: reader}, func(path string, fields map[string]any) time.Time {
		t.Helper()
		written, err := bench.Raw.Doc(path).Set(t.Context(), fields)
		if err != nil {
			t.Fatal(err)
		}
		return written.UpdateTime
	}
}

func TestEmulatorSpeechMapsPythonStates(t *testing.T) {
	t.Parallel()
	for _, tc := range speechCases() {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			src, seed := emulatorSource(t)
			if tc.state != "" {
				seed(speechNamespace+"_jobs/seg", speechFields(tc.state))
			}
			assertSpeechCase(t, src, tc)
		})
	}
}

func TestEmulatorLedgerScansOnlyTheScopedOwner(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	after := time.Unix(10, 0).UTC()
	collection := "/sync_content_ledger/"
	seed("users/u"+collection+"old", ledgerFields(after))
	seed("users/other"+collection+"first-for-other-owner", ledgerFields(after.Add(time.Second)))
	seed("users/u"+collection+"second", ledgerFields(after.Add(3*time.Second)))
	first := ledgerFields(after.Add(2 * time.Second))
	first["usage_committed_seconds"] = 0.0
	seed("users/u"+collection+"first", first)
	a := queuetest.Admitting(t, "u")
	rows, err := src.Ledger(t.Context(), a, "u", shadow.LedgerCursor{At: after}, 10)
	if err != nil || len(rows) != 2 {
		t.Fatalf("ledger count = %d, err=%v", len(rows), err)
	}
	if rows[0].ContentKey != "first" || rows[1].ContentKey != "second" ||
		!rows[0].CreatedAt.Equal(after.Add(2*time.Second)) || rows[0].Protocol != "batch_v1" ||
		rows[0].Namespace != speechNamespace || rows[0].Status != "processing" ||
		len(rows[0].SegmentIDs) != 2 || rows[0].SegmentIDs[0] != "seg" || rows[0].SegmentIDs[1] != "next" {
		t.Fatalf("ledger = %+v", rows)
	}
	if rows[0].UsageCommittedSeconds == nil || *rows[0].UsageCommittedSeconds != 0 || rows[1].UsageCommittedSeconds != nil {
		t.Fatal("ledger did not preserve measured zero and absent usage separately")
	}
	bounded, err := src.Ledger(t.Context(), a, "u", shadow.LedgerCursor{At: after}, 1)
	if err != nil || len(bounded) != 1 || bounded[0].ContentKey != "first" {
		t.Fatalf("bounded ledger count = %d, err=%v", len(bounded), err)
	}
}

func TestEmulatorLedgerPagesThroughOneTimestamp(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	at := time.Unix(10, 123456000).UTC()
	want := []string{"a", "b", "c", "d", "e", "later"}
	for _, key := range want[:5] {
		seed("users/u/sync_content_ledger/"+key, ledgerFields(at))
	}
	seed("users/u/sync_content_ledger/later", ledgerFields(at.Add(time.Microsecond)))
	a := queuetest.Admitting(t, "u")
	var got []string
	cursor := shadow.LedgerCursor{At: at.Add(-time.Second)}
	for {
		rows, err := src.Ledger(t.Context(), a, "u", cursor, 2)
		if err != nil {
			t.Fatal(err)
		}
		for _, row := range rows {
			got = append(got, row.ContentKey)
			cursor = shadow.LedgerCursor{At: row.CreatedAt, ContentKey: row.ContentKey}
		}
		if len(rows) < 2 || len(got) > len(want) {
			break
		}
	}
	if !slices.Equal(got, want) {
		t.Fatalf("paged ledger = %v, want every row once in order", got)
	}
}

func ledgerFields(created time.Time) map[string]any {
	return map[string]any{
		"created_at": created, "job_id": "job", "status": "processing", "dispatch_protocol": "batch_v1",
		"batch_pipeline": map[string]any{"protocol_version": 1, "namespace": speechNamespace, "segment_ids": []string{"seg", "next"}},
	}
}

func TestEmulatorDevLedgerUsesPythonStageSuffix(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	src.Namespace = "batch_pipeline_dev"
	at := time.Unix(10, 0).UTC()
	seed("users/u/sync_content_ledger/prod-row", ledgerFields(at))
	seed("users/u/sync_content_ledger_dev/dev-row", ledgerFields(at))
	rows, err := src.Ledger(t.Context(), queuetest.Admitting(t, "u"), "u", shadow.LedgerCursor{At: at.Add(-time.Second)}, 10)
	if err != nil || len(rows) != 1 || rows[0].ContentKey != "dev-row" {
		t.Fatalf("dev ledger = %+v, err=%v", rows, err)
	}
}

func TestEmulatorReadsCommitChainAndOwnerTail(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	at := seed(speechNamespace+"_results/seg", map[string]any{
		"owner_id": "u", "segment_id": "seg", "previous_segment_id": "before", "conversation_id": "conversation",
		"log_sequence": 17, "late_capture": true, "committed_at": 1234.5,
	})
	seed(speechNamespace+"_owners/0bfe935e70c321c7ca3afc75ce0d0ca2f98b5422e008bb31c00c6d7f1f1c0ad6", map[string]any{
		"log_tail": "seg", "log_sequence": 17,
	})
	a := queuetest.Admitting(t, "u")
	rows, err := src.Results(t.Context(), a, []string{"seg", "missing"})
	if err != nil || len(rows) != 2 {
		t.Fatalf("result count = %d, err=%v", len(rows), err)
	}
	if row := rows[0]; !row.Exists || row.SegmentID != "seg" || row.PreviousSegmentID != "before" ||
		row.ConversationID != "conversation" || row.LogSequence != 17 || !row.LateCapture ||
		row.CommittedAt != 1234.5 || !row.UpdateTime.Equal(at) {
		t.Fatalf("result = %+v", row)
	}
	if row := rows[1]; row.Exists || row.SegmentID != "missing" || !row.UpdateTime.IsZero() {
		t.Fatalf("missing result = %+v", row)
	}
	tail, seq, err := src.OwnerTail(t.Context(), a, "u")
	if err != nil || tail != "seg" || seq != 17 {
		t.Fatalf("owner tail = %q, sequence=%d, err=%v", tail, seq, err)
	}
}

func TestEmulatorJobMappingRetainsTimingAndMeasuredZero(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	fields := speechFields("result_ready")
	fields["stt_route"] = map[string]any{"stt_route": "provider"}
	fields["provider_attempts"] = []map[string]any{{"attempt": 1}, {"attempt": 2}}
	fields["measured_held_vad_speech_seconds"] = 0
	fields["capture_at"], fields["duration_seconds"] = 1234.25, 2.0
	at := seed(speechNamespace+"_jobs/seg", fields)
	jobs, err := src.Jobs(t.Context(), queuetest.Admitting(t, "u"), []string{"seg"})
	if err != nil || len(jobs) != 1 {
		t.Fatalf("job count = %d, err=%v", len(jobs), err)
	}
	job := jobs[0]
	if !job.UpdateTime.Equal(at) || job.Route != "provider" || job.VendorAttempts != 2 || job.ResultDigest == "" ||
		job.CaptureAt != 1234.25 || job.DurationSeconds != 2 ||
		job.HeldSpeechSeconds == nil || *job.HeldSpeechSeconds != 0 {
		t.Fatalf("job = %+v", job)
	}
}

func TestEmulatorDeletionMarkerHoldsAdmissionAndWorker(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	seed("account_deletions/u", map[string]any{"wipe_status": "pending"})
	assertDeletionFence(t, src)
}

func TestEmulatorRejectsBrokenCommitLinks(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	a := queuetest.Admitting(t, "u")
	for _, previous := range []any{nil, "", 123} {
		seed(speechNamespace+"_results/seg", map[string]any{
			"owner_id": "u", "segment_id": "seg", "previous_segment_id": previous, "log_sequence": 2,
		})
		if _, err := src.Results(t.Context(), a, []string{"seg"}); err == nil {
			t.Errorf("accepted predecessor %v at sequence 2", previous)
		}
	}
	seed(speechNamespace+"_results/seg", map[string]any{
		"owner_id": "u", "segment_id": "seg", "previous_segment_id": nil, "log_sequence": 1,
	})
	if _, err := src.Results(t.Context(), a, []string{"seg"}); err != nil {
		t.Fatal(err)
	}
}

func TestEmulatorRejectsBrokenOwnerTail(t *testing.T) {
	t.Parallel()
	src, seed := emulatorSource(t)
	a := queuetest.Admitting(t, "u")
	const path = speechNamespace + "_owners/0bfe935e70c321c7ca3afc75ce0d0ca2f98b5422e008bb31c00c6d7f1f1c0ad6"
	for _, fields := range []map[string]any{
		{"log_sequence": 2},
		{"log_sequence": 2, "log_tail": 42},
		{"log_sequence": "2", "log_tail": "seg"},
		{"log_tail": "seg"},
		{"log_sequence": -1},
	} {
		seed(path, fields)
		if _, _, err := src.OwnerTail(t.Context(), a, "u"); err == nil {
			t.Errorf("accepted incomplete log head %v", fields)
		}
	}
	seed(path, map[string]any{})
	if tail, seq, err := src.OwnerTail(t.Context(), a, "u"); err != nil || tail != "" || seq != 0 {
		t.Fatalf("new owner: %q, %d, %v", tail, seq, err)
	}
}
