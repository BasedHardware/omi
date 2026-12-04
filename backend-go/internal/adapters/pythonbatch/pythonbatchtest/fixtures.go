// Package pythonbatchtest seeds synthetic Python batch state in Firestore emulators.
// TestRecordedCasesSeedPythonDocuments checks the wire shape and staged fixture writes.
package pythonbatchtest

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Namespace is Python's batch namespace (backend/database/batch_pipeline_store.py:355).
// The fixtures use it only inside a docstoretest emulator project.
const Namespace = "batch_pipeline_prod"

const duration = 12.0

// Case is one owner and its recorded Python history. After the shadow has observed the initial state,
// Advance writes any additional Python state needed to exercise the case.
type Case struct {
	Name       string
	Owner      string
	SegmentIDs []string
	// Want describes the expected verdict on the dimension this case exercises.
	Want    string
	initial []document
	later   []document
}

type document struct {
	path   string
	fields map[string]any
}

// Cases returns the recorded histories anchored to now, with one isolated owner per case.
func Cases(now time.Time) []Case {
	at := now.UTC().Truncate(time.Second).Add(-2 * time.Minute)
	inOrder := completed("in-order", at, 3, 3*duration, "match")
	outOfOrder := completed("out-of-order-completion", at, 2, 2*duration, "match")
	// B becomes result-ready before A. Python's strict merge still commits A first.
	// backend/utils/batch_pipeline/scheduler.py:1027; merge.py:940-958.
	outOfOrder.initial[0].fields["ready_at"] = unix(at.Add(42 * time.Second))
	outOfOrder.initial[2].fields["ready_at"] = unix(at.Add(40 * time.Second))

	replayed := completed("replayed-content-id", at, 1, duration, "replayed")
	// Python returns the existing receipt without rewriting it on a content ID replay.
	// backend/database/batch_pipeline_intake.py:152-164. Run another ingest pass unchanged.

	return []Case{
		inOrder,
		outOfOrder,
		lateCapture(at),
		quarantine("quarantined", at, true),
		deleting(at),
		replayed,
		quarantine("missing-optional-field", at, false),
		provider(at),
		silence(at),
	}
}

func newCase(name string, n int, want string) Case {
	c := Case{Name: name, Owner: "synthetic-" + name, Want: want}
	for i := range n {
		c.SegmentIDs = append(c.SegmentIDs, fmt.Sprintf("%s-%d", c.Owner, i+1))
	}
	return c
}

func completed(name string, at time.Time, n int, usage float64, want string) Case {
	c := newCase(name, n, want)
	var previous any
	for i, segment := range c.SegmentIDs {
		capture := at.Add(time.Duration(i) * 15 * time.Second)
		committed := at.Add(time.Duration(45+i) * time.Second)
		j, r := c.commit(segment, capture, committed, previous, int64(i+1), false, "success")
		c.initial = append(c.initial, j, r)
		previous = segment
	}
	last := c.SegmentIDs[n-1]
	c.initial = append(c.initial, c.tail(last, int64(n), position(last, at.Add(time.Duration(n-1)*15*time.Second))),
		c.ledger("upload", at, c.SegmentIDs, "completed", &usage))
	return c
}

func lateCapture(at time.Time) Case {
	c := completed("late-capture", at, 1, duration, "match")
	first := c.SegmentIDs[0]
	late := c.Owner + "-2"
	c.SegmentIDs = append(c.SegmentIDs, late)
	admitted := at.Add(50 * time.Second)
	j, r := c.commit(late, at.Add(-time.Minute), admitted.Add(time.Second), first, 2, true, "success")
	seconds := duration
	c.later = []document{j, r, c.tail(late, 2, position(first, at)),
		c.ledger("late-upload", admitted, []string{late}, "completed", &seconds)}
	return c
}

func quarantine(name string, at time.Time, measured bool) Case {
	c := newCase(name, 1, "match")
	j := c.job(c.SegmentIDs[0], at)
	// backend/utils/batch_pipeline/scheduler.py:297,1076-1082; retry_policy.py:26-38.
	j.fields["state"] = "quarantined"
	j.fields["merge_pending"] = false
	j.fields["attempt"] = 1
	// Older held jobs can omit the measurement (provider_stt.py:254-262,435-443).
	if measured {
		j.fields["measured_held_vad_speech_seconds"] = 0.0
	}
	// Only held units with no recovery remaining can produce a terminal partial.
	// Leave the ledger processing here, as a quarantined unit can still be recovered.
	c.initial = []document{j, c.ledger("upload", at, c.SegmentIDs, "processing", nil)}
	return c
}

func deleting(at time.Time) Case {
	c := newCase("deletion-mid-run", 1, "match after erase")
	c.initial = []document{c.job(c.SegmentIDs[0], at), c.ledger("upload", at, c.SegmentIDs, "processing", nil)}
	// backend/database/batch_pipeline_privacy.py:827-829; backend/database/users.py:541.
	c.later = []document{{"account_deletions/" + c.Owner, map[string]any{
		"wipe_status": "pending", "wipe_queued_at": at.Add(50 * time.Second),
	}}}
	return c
}

func provider(at time.Time) Case {
	c := completed("provider-two-attempts", at, 1, duration, "go_fewer")
	j := c.initial[0].fields
	// backend/utils/batch_pipeline/provider_stt_admission.py:65-71,98,142-156.
	j["policy"] = policy("provider", "unsupported_language", "modulate")
	j["attempt"] = 0 // Provider admission leaves the GPU attempt counter at zero.
	j["stt_route"] = map[string]any{
		"stt_route": "provider", "provider_reason": "unsupported_language", "provider_service": "modulate", "language": "ja",
	}
	// backend/utils/batch_pipeline/provider_stt.py:344,373;
	// vendor_route_contracts.py:361-378,382,412-423; backend/utils/observability/reasons.py:727-730.
	j["provider_attempts"] = []map[string]any{
		vendorAttempt(1, "modulate", "timeout", at.Add(28*time.Second)),
		vendorAttempt(2, "soniox", "ok", at.Add(36*time.Second)),
	}
	return c
}

func vendorAttempt(number int, service, outcome string, at time.Time) map[string]any {
	return map[string]any{
		"attempt": number, "service": service, "token": fmt.Sprintf("synthetic-attempt-%d", number),
		"privacy_generation": 1, "started_at": unix(at), "table_version": "synthetic-version",
		"outcome": outcome, "settled_at": unix(at.Add(time.Second)), "audio_seconds": duration,
	}
}

func silence(at time.Time) Case {
	// Positive captured duration with zero charged speech. The slice models Go speech using
	// captured duration, so the comparison should expose a real measurement gap here.
	c := completed("zero-speech", at, 1, 0, "speech_diff")
	j, r := c.commit(c.SegmentIDs[0], at, at.Add(45*time.Second), nil, 1, false, "silence")
	// backend/database/batch_pipeline_projection.py:932-943,1102-1107. A kept silence
	// receipt has no conversation assignment and its projection speech is exactly zero.
	j.fields["conversation_id"] = nil
	r.fields["conversation_id"] = nil
	r.fields["projection"] = map[string]any{"state": "ready", "speech_seconds": 0.0}
	r.fields["projection_state"] = "completed"
	c.initial[0], c.initial[1] = j, r
	return c
}

func (c Case) job(segment string, at time.Time) document {
	// WorkItem fields from backend/utils/batch_pipeline/contracts.py:82-92, serialized
	// by scheduler.py:431,452-475. The GPU route is frozen in policy, per
	// backend/config/policy/batch.py:67-70; only provider jobs stamp top-level stt_route.
	return document{Namespace + "_jobs/" + segment, map[string]any{
		"segment_id": segment, "owner_id": c.Owner, "owner_key": ownerKey(c.Owner),
		"capture_at": unix(at), "duration_seconds": duration, "privacy_generation": 1,
		"conversation_id": c.Owner + "-conversation", "protocol_version": 1,
		"policy": policy("parakeet", "none", "none"), "state": "ready", "attempt": 0,
		"merge_pending": true, "late_capture": false,
	}}
}

func policy(route, reason, service string) map[string]any {
	// backend/config/policy/batch.py:56-70.
	return map[string]any{
		"schema_version": 1, "batch_enabled": true,
		"stt_route": route, "provider_reason": reason, "provider_service": service,
	}
}

func (c Case) commit(segment string, capture, at time.Time, previous any, sequence int64, late bool, outcome string) (document, document) {
	j := c.job(segment, capture)
	// WorkResult wire fields from backend/utils/batch_pipeline/contracts.py:346-350,368-378.
	result := map[string]any{"segment_id": segment, "result_uri": "gs://synthetic.invalid/" + segment, "outcome": outcome}
	// backend/utils/batch_pipeline/scheduler.py:1027; merge.py:979-981.
	j.fields["state"], j.fields["merge_pending"], j.fields["attempt"] = "committed", false, 1 // scheduler.py:297
	j.fields["result"], j.fields["ready_at"], j.fields["late_capture"] = result, unix(at.Add(-time.Second)), late
	// backend/utils/batch_pipeline/merge.py:940-961,979.
	r := document{Namespace + "_results/" + segment, map[string]any{
		"segment_id": segment, "capture_at": unix(capture), "protocol_version": 1,
		"owner_id": c.Owner, "owner_key": ownerKey(c.Owner), "conversation_id": j.fields["conversation_id"],
		"privacy_generation": 1, "previous_segment_id": previous, "log_sequence": sequence,
		"late_capture": late, "committed_at": unix(at), "result": result, "projection_state": "pending",
		"fresh_capture": false,
	}}
	return j, r
}

func position(segment string, capture time.Time) map[string]any {
	// backend/utils/batch_pipeline/merge.py:939-945.
	return map[string]any{"capture_at": unix(capture), "segment_id": segment}
}

func (c Case) tail(segment string, sequence int64, watermark map[string]any) document {
	// backend/utils/batch_pipeline/merge.py:989-995; scheduler.py:1373-1378.
	return document{Namespace + "_owners/" + ownerKey(c.Owner), map[string]any{
		"log_tail": segment, "log_sequence": sequence, "watermark": watermark, "revision": sequence,
	}}
}

func (c Case) ledger(contentID string, at time.Time, segments []string, status string, usage *float64) document {
	// backend/database/sync_ledger.py:104-106; batch_pipeline_intake.py:42,349-370.
	row := map[string]any{
		"status": status, "job_id": c.Owner + "-" + contentID, "lane": "batch", "dispatch_protocol": "batch_v1",
		"created_at": at, "updated_at": at,
		"batch_pipeline": map[string]any{"protocol_version": 1, "namespace": Namespace, "segment_ids": segments},
	}
	if usage != nil {
		// backend/database/batch_pipeline_projection.py:1515-1519;
		// sync_ledger.py:895-905 stamps the completed status.
		row["usage_committed_seconds"] = *usage
		row["usage_committed_at"] = at.Add(52 * time.Second)
		row["updated_at"] = row["usage_committed_at"]
	}
	return document{"users/" + c.Owner + "/sync_content_ledger/" + contentID, row}
}

func ownerKey(owner string) string {
	// backend/utils/batch_pipeline/scheduler.py:76-77.
	digest := sha256.Sum256([]byte(owner))
	return hex.EncodeToString(digest[:])
}

func unix(t time.Time) float64 {
	return float64(t.UnixMicro()) / 1e6
}

// Seed creates the initial Firestore documents in the supplied emulator.
func (c Case) Seed(t *testing.T, b docstoretest.Bench) {
	t.Helper()
	write(t, b, c.initial)
}

// Advance applies later Python writes and returns their exact emulator update times.
func (c Case) Advance(t *testing.T, b docstoretest.Bench) map[string]time.Time {
	t.Helper()
	return write(t, b, c.later)
}

func write(t *testing.T, b docstoretest.Bench, docs []document) map[string]time.Time {
	t.Helper()
	updates := make(map[string]time.Time, len(docs))
	for _, doc := range docs {
		ref := b.Raw.Doc(doc.path)
		result, err := ref.Set(t.Context(), doc.fields)
		if err != nil {
			t.Fatalf("write synthetic Python state: %v", err)
		}
		updates[ref.Path] = result.UpdateTime
	}
	return updates
}
