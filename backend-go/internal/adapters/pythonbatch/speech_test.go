package pythonbatch

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const speechNamespace = "batch_pipeline_prod"

type speechCase struct {
	name, state, wantDigest string
	outcome                 queue.Outcome
}

func speechCases() []speechCase {
	sum := sha256.Sum256([]byte("fixture-result-refsilence"))
	digest := "py:" + hex.EncodeToString(sum[:])
	pending := queue.Yield(CausePythonPending, time.Minute)
	held := queue.Fail(CausePythonHeld)
	return []speechCase{
		{name: "ready result is a digest", state: "result_ready", wantDigest: digest},
		{name: "committed result is a digest", state: "committed", wantDigest: digest},
		{name: "ready job yields", state: "ready", outcome: pending},
		{name: "leased job yields", state: "leased", outcome: pending},
		{name: "retrying job yields", state: "retry", outcome: pending},
		{name: "pending provider job yields", state: "provider_pending", outcome: pending},
		{name: "running provider job yields", state: "provider_running", outcome: pending},
		{name: "pending record yields", state: "record_pending", outcome: pending},
		{name: "record awaiting recovery yields", state: "record_recovery_waiting", outcome: pending},
		{name: "superseded provider job fails held", state: "provider_superseded", outcome: held},
		{name: "privacy-blocked job fails held", state: "privacy_blocked", outcome: held},
		{name: "quarantined job fails held", state: "quarantined", outcome: held},
		{name: "allowance held job fails held", state: "allowance_held", outcome: held},
		{name: "vendor held job fails held", state: "vendor_held", outcome: held},
		{name: "dead job fails held", state: "dead", outcome: held},
		{name: "absent job fails gone", outcome: queue.Fail(CausePythonGone)},
		{name: "unknown state fails unreadable", state: "unrecognized", outcome: queue.Fail(CausePythonUnreadable)},
	}
}

func speechFields(state string) map[string]any {
	fields := map[string]any{"owner_id": "u", "segment_id": "seg", "state": state}
	if state == "result_ready" || state == "committed" {
		fields["result"] = map[string]any{"result_uri": "fixture-result-ref", "outcome": "silence"}
	}
	return fields
}

func TestSpeechMapsPythonStatesToQueueOutcomes(t *testing.T) {
	t.Parallel()
	for _, tc := range speechCases() {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			doc := docstore.Snapshot{Exists: tc.state != "", Fields: speechFields(tc.state)}
			src := Source{Namespace: speechNamespace, R: memoryReads{docs: map[docstore.Ref]docstore.Snapshot{
				testRef(t, speechNamespace+"_jobs", "seg"): doc,
			}}}
			assertSpeechCase(t, src, tc)
		})
	}
}

func assertSpeechCase(t *testing.T, src Source, tc speechCase) {
	t.Helper()
	req := batchunit.Request{Owner: "u", UnitID: "seg"}
	g := queuetest.Guarded(t, "u", "job")
	speech := ResultSpeech{Source: &src}
	got, err := speech.Transcribe(t.Context(), g, req)
	assertSpeechResult(t, got, err, tc)
	recovered, err := speech.Recover(t.Context(), g, req)
	assertSpeechResult(t, recovered, err, tc)
	if tc.outcome != nil && tc.outcome != queue.Fail(CausePythonUnreadable) && !errors.Is(err, batchunit.ErrNotCommitted) {
		t.Fatalf("recovery must report no committed result: %v", err)
	}
}

func assertSpeechResult(t *testing.T, got batchunit.Transcript, err error, tc speechCase) {
	t.Helper()
	if tc.outcome == nil {
		if err != nil || got.Text != tc.wantDigest {
			t.Fatalf("speech did not return the expected digest: %v", err)
		}
		return
	}
	if err == nil || got.Text != "" || queue.FromError(err, batchunit.CauseStepFailed) != tc.outcome {
		t.Fatalf("speech outcome = %v, want %v, err=%v", queue.FromError(err, batchunit.CauseStepFailed), tc.outcome, err)
	}
}

func TestSpeechDoesNotDefaultMissingResultOutcome(t *testing.T) {
	t.Parallel()
	src := Source{Namespace: speechNamespace, R: memoryReads{docs: map[docstore.Ref]docstore.Snapshot{
		testRef(t, speechNamespace+"_jobs", "seg"): {
			Exists: true, Fields: map[string]any{
				"owner_id": "u", "segment_id": "seg", "state": "result_ready",
				"result": map[string]any{"result_uri": "fixture-result-ref"},
			},
		},
	}}}
	assertSpeechCase(t, src, speechCase{outcome: queue.Fail(CausePythonUnreadable)})
}

func TestPendingBackoffDoublesAndCapsUsingStoredEnqueueTime(t *testing.T) {
	t.Parallel()
	enqueued := 1234.25
	for _, tc := range []struct {
		age, want time.Duration
	}{
		{0, time.Minute}, {59 * time.Second, time.Minute}, {time.Minute, 2 * time.Minute},
		{3 * time.Minute, 4 * time.Minute}, {7 * time.Minute, 8 * time.Minute}, {15 * time.Minute, 10 * time.Minute},
		{48 * time.Hour, 10 * time.Minute},
	} {
		speech := ResultSpeech{Source: &Source{Clock: clock.Fixed{T: time.Unix(1234, 250_000_000).Add(tc.age)}}}
		if got := speech.pendingDelay(&enqueued); got != tc.want {
			t.Errorf("pending after %v: delay = %v, want %v", tc.age, got, tc.want)
		}
	}
}

func TestAccountsAndRecoveryFailClosedOnDeletion(t *testing.T) {
	t.Parallel()
	src := Source{Namespace: speechNamespace, R: memoryReads{marker: map[string]any{}}}
	assertDeletionFence(t, src)
}

func assertDeletionFence(t *testing.T, src Source) {
	t.Helper()
	g := queuetest.Guarded(t, "u", "job")
	a := queuetest.Admitting(t, "u")
	accounts := Accounts{Source: &src}
	want := queue.Hold(CausePythonHeld, time.Minute)
	deleting, err := src.Deleting(t.Context(), a, "u")
	if err != nil || !deleting {
		t.Fatalf("deletion marker = %t, %v", deleting, err)
	}
	if _, err = accounts.Admissible(t.Context(), a, "u"); !errors.Is(err, docstore.ErrOwnerDeleting) || queue.FromError(err, "") != want {
		t.Fatalf("admission on deleted account = %v", err)
	}
	if _, err = accounts.Runnable(t.Context(), g, "u"); !errors.Is(err, docstore.ErrOwnerDeleting) || queue.FromError(err, "") != want {
		t.Fatalf("worker on deleted account = %v", err)
	}
	speech := ResultSpeech{Source: &src}
	if _, err = speech.Recover(t.Context(), g, batchunit.Request{Owner: "u", UnitID: "seg"}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("recovery on deleted account = %v", err)
	}
}

func TestAccountsWithoutMarkerReturnsUnversionedFunding(t *testing.T) {
	t.Parallel()
	accounts := Accounts{Source: &Source{R: memoryReads{}}}
	a := queuetest.Admitting(t, "u")
	if funding, err := accounts.Admissible(t.Context(), a, "u"); err != nil || funding != (batchunit.AccountFunding{}) {
		t.Fatalf("account funding = %+v, %v", funding, err)
	}
}

func TestSpeechRejectsInvalidWorkResult(t *testing.T) {
	t.Parallel()
	for _, result := range []map[string]any{
		{"segment_id": "other", "result_uri": "ref", "outcome": "success"},
		{"segment_id": "seg", "result_uri": "ref", "outcome": "unknown"},
		{"segment_id": "seg", "result_uri": strings.Repeat("x", 2049), "outcome": "silence"},
	} {
		fields := speechFields("committed")
		fields["result"] = result
		src := Source{Namespace: speechNamespace, R: memoryReads{docs: map[docstore.Ref]docstore.Snapshot{
			testRef(t, speechNamespace+"_jobs", "seg"): {Exists: true, Fields: fields},
		}}}
		assertSpeechCase(t, src, speechCase{outcome: queue.Fail(CausePythonUnreadable)})
	}
}
