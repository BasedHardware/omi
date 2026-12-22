package pushdrecord

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const conversation = "users/owner/conversations/capture"

func recordBench(t *testing.T) (docstoretest.Bench, Store) {
	t.Helper()
	bench := docstoretest.Open(t)
	return bench, Store{
		Docs: bench.Store, Clock: clock.Fixed{T: time.Unix(10000, 0)},
		Producer: Producer{Pod: "pushd-test", StartedAt: 9900},
		Config:   Config{Stage: "prod", RefusedStamp: true, NativeWake: true},
	}
}

func write(t *testing.T, b docstoretest.Bench, path string, fields row) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func read(t *testing.T, b docstoretest.Bench, path string) row {
	t.Helper()
	snap, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func testSessions(t *testing.T, fields row) row {
	t.Helper()
	sessions, err := uploadSessions(fields)
	if err != nil {
		t.Fatal(err)
	}
	return sessions
}

func begin(t *testing.T, s Store, token string, wantLate bool) {
	t.Helper()
	ok, late, err := s.Begin(t.Context(), "owner", "capture", token)
	if err != nil || !ok || late != wantLate {
		t.Fatalf("Begin = (%t, %t, %v), want (true, %t, nil)", ok, late, err, wantLate)
	}
}

func seal(t *testing.T, s Store, want SealOutcome) {
	t.Helper()
	if got, err := s.Seal(t.Context(), "owner", "capture"); err != nil || got != want {
		t.Fatalf("Seal = (%q, %v), want (%q, nil)", got, err, want)
	}
}

func TestExactTokensAndMarker(t *testing.T) {
	bench, store := recordBench(t)
	ctx := t.Context()
	write(t, bench, conversation, row{
		"record_lane_owner": "batch_live_v1",
		sessionsField:       row{"python": true},
	})
	begin(t, store, "first", false)
	begin(t, store, "first", false)
	begin(t, store, "second", false)
	current := read(t, bench, conversation)
	if current[markerField] != true || current[revisionField] != int64(2) {
		t.Fatalf("begin marker/revision: %v", current)
	}
	if err := store.Clear(ctx, "owner", "capture", "python"); !errors.Is(err, ErrToken) {
		t.Fatalf("cross-engine clear: %v", err)
	}
	other := store
	other.Producer.StartedAt++
	if err := other.Clear(ctx, "owner", "capture", "first"); !errors.Is(err, ErrToken) {
		t.Fatalf("previous process clear: %v", err)
	}
	if err := store.Clear(ctx, "owner", "capture", "first"); err != nil {
		t.Fatal(err)
	}
	if read(t, bench, conversation)[markerField] != true {
		t.Fatal("clear of first removed second token's marker")
	}
	seal(t, store, ProducerPending)
	if err := store.Clear(ctx, "owner", "capture", "second"); err != nil {
		t.Fatal(err)
	}
	current = read(t, bench, conversation)
	sessions := testSessions(t, current)
	if _, present := current[markerField]; present || len(sessions) != 1 || sessions["python"] != true {
		t.Fatalf("last pushd clear: %v", current)
	}
	seal(t, store, ProducerPending)
}

func TestAbandonLeavesTokenAndTimestamp(t *testing.T) {
	bench, store := recordBench(t)
	write(t, bench, conversation, row{"record_lane_owner": "batch_sync_v1"})
	store.Leases.Mode = "shadow"
	begin(t, store, "stop", false)
	for _, now := range []int64{10000, 11000} {
		store.Clock = clock.Fixed{T: time.Unix(now, 0)}
		if ok, err := store.Abandon(t.Context(), "owner", "capture", "stop"); err != nil || !ok {
			t.Fatalf("Abandon: %t %v", ok, err)
		}
	}
	if err := store.Clear(t.Context(), "owner", "capture", "stop"); !errors.Is(err, ErrToken) {
		t.Fatalf("abandoned clear: %v", err)
	}
	if _, err := store.Renew(t.Context(), "owner", "capture", "stop"); !errors.Is(err, ErrToken) {
		t.Fatalf("abandoned renewal: %v", err)
	}
	current := read(t, bench, conversation)
	sessions := testSessions(t, current)
	producer, owned := store.owned(sessions["stop"])
	if !owned || producer["abandoned_at"] != float64(10000) || current[markerField] != true {
		t.Fatalf("abandon: %v", current)
	}
	seal(t, store, ProducerPending)
}

func TestFailureStickyAndSealWake(t *testing.T) {
	bench, store := recordBench(t)
	store.Config.LedgerTTL = 26 * time.Hour
	write(t, bench, "users/owner", row{"data_protection_level": "standard"})
	_, segment := recordIdentity("owner", "capture")
	jobPath := "batch_pipeline_prod_jobs/" + segment
	write(t, bench, conversation, row{"record_lane_owner": "batch_sync_v1", "status": "completed"})
	job := row{"state": "record_pending", "owner_id": "owner", "conversation_id": "capture",
		"enqueued_at": 9000, "available_at": 12000}
	write(t, bench, jobPath, job)
	seal(t, store, Sealed)
	if read(t, bench, jobPath)["available_at"] != int64(12000) {
		t.Fatal("seal cancelled an unmarked intake claim")
	}
	job["record_intake_retry_at"] = 12000
	write(t, bench, jobPath, job)
	seal(t, store, Sealed)
	job = read(t, bench, jobPath)
	if job["available_at"] != int64(0) || job["record_intake_retry_at"] != nil {
		t.Fatalf("seal did not wake the exact retry: %v", job)
	}
	for range 2 {
		if err := store.MarkFailed(t.Context(), "owner", "capture"); err != nil {
			t.Fatal(err)
		}
	}
	seal(t, store, UploadFailed)
	ledger := read(t, bench, "users/owner/pipeline_ledger/capture")
	if ledger["stage"] != "failed:upload_failed" || ledger["end_at"] != float64(10000) {
		t.Fatalf("sticky failure ledger: %v", ledger)
	}
	current := read(t, bench, conversation)
	if current[revisionField] != int64(2) || current[closedField] != false || current["record_admitted_at"] != float64(10000) {
		t.Fatalf("failure/admission parity: %v", current)
	}
}

func TestRenewPreservesClocksAndRearmsCompletedInput(t *testing.T) {
	bench, store := recordBench(t)
	store.Leases = LeaseSettings{Mode: "serve", ServePercent: "100"}
	write(t, bench, "users/owner", row{})
	write(t, bench, conversation, row{"record_lane_owner": "batch_sync_v1"})
	begin(t, store, "one", false)
	store.Clock = clock.Fixed{T: time.Unix(9999, 0)}
	if late, err := store.Renew(t.Context(), "owner", "capture", "one"); late || err != nil {
		t.Fatalf("backward clock renew: %t %v", late, err)
	}
	current := read(t, bench, conversation)
	sessions := testSessions(t, current)
	producer, _ := store.owned(sessions["one"])
	if producer["last_signal_at"] != float64(10000) || producer["lease_expires_at"] != float64(13600) ||
		current[revisionField] != int64(1) {
		t.Fatalf("renew shortened a clock or advanced revision: %v", current)
	}
	current["finished_at"] = time.Unix(9990, 0)
	current[closedField], current["status"] = true, "completed"
	write(t, bench, conversation, current)
	_, segment := recordIdentity("owner", "capture")
	original := "batch_pipeline_prod_jobs/" + segment
	write(t, bench, original, row{"state": "committed", "record_input_upload_revision": 1, "policy": row{"schema_version": 1}})
	store.Clock = clock.Fixed{T: time.Unix(14000, 0)}
	if late, err := store.Renew(t.Context(), "owner", "capture", "one"); !late || err != nil {
		t.Fatalf("late renew: %t %v", late, err)
	}
	current = read(t, bench, conversation)
	recovery := read(t, bench, "batch_pipeline_prod_jobs/"+digest("record-lease-recovery-v1:owner:capture"))
	if current[closedField] != false || !truthy(current[partialField]) || current[markerField] != true ||
		current[revisionField] != int64(2) || recovery["state"] != "record_pending" || recovery["lease_recovery"] != true ||
		read(t, bench, original)["state"] != "committed" {
		t.Fatalf("bad late recovery: %v / %v", current, recovery)
	}
	begin(t, store, "late", true)
	begin(t, store, "late", true)
	if read(t, bench, conversation)[revisionField] != int64(3) {
		t.Fatal("replayed late begin advanced revision")
	}
}

func TestDeletionRefusesTransactions(t *testing.T) {
	bench, store := recordBench(t)
	write(t, bench, conversation, row{"record_lane_owner": "batch_sync_v1"})
	write(t, bench, "users/owner/deleted_conversations/capture", row{"deleted": true})
	if ok, _, err := store.Begin(t.Context(), "owner", "capture", "one"); err != nil || ok {
		t.Fatalf("begin past conversation tombstone: %t %v", ok, err)
	}
	seal(t, store, Deleted)
	bench.Mark(t, "owner", row{"wipe_status": "pending"})
	if _, _, err := store.Begin(t.Context(), "owner", "capture", "one"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("begin past account tombstone: %v", err)
	}
}

func TestPythonAndGoCustody(t *testing.T) {
	python := os.Getenv("PUSHDRECORD_TEST_PYTHON")
	if python == "" {
		t.Skip("PUSHDRECORD_TEST_PYTHON must point to a backend Python 3.11 environment")
	}
	bench, store := recordBench(t)
	project := strings.Split(bench.Raw.Doc(conversation).Path, "/")[1]
	runPython := func(phase string) {
		t.Helper()
		cmd := exec.CommandContext(t.Context(), python, "testdata/custody_fixture.py", project, phase)
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("Python phase %s: %v\n%s", phase, err, out)
		}
	}
	runPython("begin")
	seal(t, store, ProducerPending)
	begin(t, store, "go-token", false)
	runPython("clear")
	if err := store.Clear(t.Context(), "owner", "capture", "go-token"); err != nil {
		t.Fatal(err)
	}
	runPython("seal")
}

func TestProcessStart(t *testing.T) {
	t.Parallel()
	selfStat := "1 (go ) thread) S" + strings.Repeat(" 0", 18) + " 123 0"
	producer, err := LinuxProducer("pod", "cpu 0\nbtime 1000\n", selfStat)
	if err != nil || producer != (Producer{Pod: "pod", StartedAt: 1001.23}) {
		t.Fatalf("producer %v: %v", producer, err)
	}
}

func TestLeaseCohortGolden(t *testing.T) {
	t.Parallel()
	// CPython config.policy.batch.cohort_bucket(uid, 'record-token-lease').
	for _, sample := range []struct {
		uid, percent string
		want         bool
	}{
		{"synthetic", "15", false}, {"synthetic", "16", true},
		{"alpha", "3", false}, {"alpha", "4", true},
		{"été", "38", false}, {"été", "39", true},
	} {
		settings := LeaseSettings{Mode: "serve", Seconds: "3600.5", ServePercent: sample.percent}
		if got := settings.forOwner(sample.uid); got != (Lease{Active: true, Serving: sample.want, Seconds: 3600.5}) {
			t.Errorf("uid %q pct %s: %+v", sample.uid, sample.percent, got)
		}
	}
}

var _ interface {
	Begin(context.Context, string, string, string) (bool, bool, error)
	Renew(context.Context, string, string, string) (bool, error)
	Clear(context.Context, string, string, string) error
	Seal(context.Context, string, string) (SealOutcome, error)
	MarkFailed(context.Context, string, string) error
	Abandon(context.Context, string, string, string) (bool, error)
	Lease(string) Lease
} = Store{}

func TestClearAndSealExactDrain(t *testing.T) {
	b, s := recordBench(t)
	ctx := t.Context()
	write(t, b, conversation, row{"record_lane_owner": "batch_live_v1"})
	begin(t, s, "first", false)
	begin(t, s, "second", false)
	other := s
	other.Producer.StartedAt++
	if _, err := other.ClearAndSeal(ctx, "owner", "capture", "first"); !errors.Is(err, ErrToken) {
		t.Fatalf("foreign clear: %v", err)
	}
	if got, err := s.ClearAndSeal(ctx, "owner", "capture", "first"); err != nil || got != ProducerPending {
		t.Fatalf("concurrent producer: %s %v", got, err)
	}
	current := read(t, b, conversation)
	if current[closedField] != false || current[markerField] != true || len(testSessions(t, current)) != 1 || testSessions(t, current)["second"] == nil {
		t.Fatal("cleared a concurrent producer")
	}
	current["retained_without_transcription_at"] = nil
	write(t, b, conversation, current)
	if _, err := s.ClearAndSeal(ctx, "owner", "capture", "second"); !errors.Is(err, ErrRetained) {
		t.Fatalf("retention: %v", err)
	}
	current = read(t, b, conversation)
	if testSessions(t, current)["second"] == nil {
		t.Fatal("cleared retained producer")
	}
	delete(current, "retained_without_transcription_at")
	write(t, b, conversation, current)
	observed := 0
	s.Config.ObserveSeal = func(context.Context, Observation) { observed++ }
	for range 2 {
		if got, err := s.ClearAndSeal(ctx, "owner", "capture", "second"); err != nil || got != Sealed {
			t.Fatalf("lost reply: %s %v", got, err)
		}
	}
	current = read(t, b, conversation)
	if observed != 1 || current[closedField] != true || current[markerField] != nil || current[revisionField] != int64(2) || len(testSessions(t, current)) != 0 {
		t.Fatal("seal replay changed custody or repeated observation")
	}
	begin(t, s, "third", false)
	if _, err := s.Abandon(ctx, "owner", "capture", "third"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ClearAndSeal(ctx, "owner", "capture", "third"); !errors.Is(err, ErrToken) {
		t.Fatalf("abandoned token: %v", err)
	}
}
