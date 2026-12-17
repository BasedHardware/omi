package finalizationdocs

import (
	"encoding/json"
	"errors"
	"maps"
	"math"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// TestBackfillPlannedSyncIntent locks the pure admission decision. It does not
// open Firestore. An absent data_protection_level defaults to enhanced and binds;
// only an explicit non-standard/non-enhanced level is refused.
func TestBackfillPlannedSyncIntent(t *testing.T) {
	t.Parallel()
	ref := finalization.Ref{Owner: "owner", ID: "conv"}
	base := func() document {
		return document{
			"finalization_engine":      "pending",
			"finalization_owner_epoch": int64(1),
			"finalization_revision":    int64(1),
			"sync_content_revision":    int64(7),
			"status":                   string(rules.Processing),
			"data_protection_level":    "enhanced",
		}
	}
	bindNext := finalization.Intent{
		Ref: ref, JobID: finalization.JobID(ref, 2), Trigger: rules.SyncUpdate,
		OwnerEpoch: 2, Revision: 2, SourceRevision: 7,
	}
	cases := []struct {
		name   string
		row    document
		mutate func(document)
		want   finalization.Intent
	}{
		{name: "enhanced pending processing binds the next revision", want: bindNext},
		{name: "standard protection also binds", mutate: func(row document) { row["data_protection_level"] = "standard" }, want: bindNext},
		{name: "in progress status binds", mutate: func(row document) { row["status"] = string(rules.InProgress) }, want: bindNext},
		{name: "completed status binds", mutate: func(row document) { row["status"] = string(rules.Completed) }, want: bindNext},
		{name: "missing protection level binds", mutate: func(row document) { delete(row, "data_protection_level") }, want: bindNext},
		{name: "explicit private level is refused", mutate: func(row document) { row["data_protection_level"] = "private" }},
		{name: "untrimmed enhanced is refused", mutate: func(row document) { row["data_protection_level"] = "enhanced " }},
		{name: "locked row is refused", mutate: func(row document) { row["is_locked"] = true }},
		{name: "deleted row is refused", mutate: func(row document) { row["deleted"] = true }},
		{name: "is_deleted row is refused", mutate: func(row document) { row["is_deleted"] = true }},
		{name: "discarded row is refused", mutate: func(row document) { row["discarded"] = true }},
		{name: "deferred row is refused", mutate: func(row document) { row["deferred"] = true }},
		{name: "failed status is refused", mutate: func(row document) { row["status"] = string(rules.Failed) }},
		{name: "empty status is refused", mutate: func(row document) { row["status"] = "" }},
		{name: "hold key present is refused even when false", mutate: func(row document) { row["sync_processing_hold"] = false }},
		{name: "recording row is refused", mutate: func(row document) { row["recording"] = true }},
		{name: "v3 derived row is refused", mutate: func(row document) { row["v3_derived"] = true }},
		{name: "bridge pending row is refused", mutate: func(row document) { row["sync_bridge_pending"] = true }},
		{name: "merged row is refused", mutate: func(row document) { row["sync_merged_into"] = "other" }},
		{name: "capture group is refused", mutate: func(row document) { row["capture_group"] = "g" }},
		{name: "batch live lane is refused", mutate: func(row document) { row["record_lane_owner"] = "batch_live_v1" }},
		{name: "batch sync lane is refused", mutate: func(row document) { row["record_lane_owner"] = "batch_sync_v1" }},
		{name: "non pending engine without a matching job is refused", mutate: func(row document) { row["finalization_engine"] = "python" }},
		{name: "zero epoch is refused before admission", mutate: func(row document) { row["finalization_owner_epoch"] = int64(0) }},
		{name: "negative revision is refused", mutate: func(row document) { row["finalization_revision"] = int64(-1) }},
		{name: "zero source revision is refused", mutate: func(row document) { row["sync_content_revision"] = int64(0) }},
		{name: "epoch at max int does not bind", mutate: func(row document) { row["finalization_owner_epoch"] = int64(math.MaxInt64) }},
		{name: "revision at max int does not bind", mutate: func(row document) { row["finalization_revision"] = int64(math.MaxInt64) }},
		{name: "a job id without matching custody is refused", mutate: func(row document) { row["finalization_job_id"] = "not-the-job" }},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			row := base()
			if tc.row != nil {
				row = tc.row
			}
			if tc.mutate != nil {
				tc.mutate(row)
			}
			if got := plannedSyncIntent(ref, row); got != tc.want {
				t.Fatalf("plannedSyncIntent() = %+v, want %+v", got, tc.want)
			}
		})
	}
}

func TestBackfillPlannedSyncIntentReusesMatchingCustody(t *testing.T) {
	t.Parallel()
	ref := finalization.Ref{Owner: "owner", ID: "conv"}
	const revision, epoch, source int64 = 4, 2, 9
	id := finalization.JobID(ref, revision)
	job := map[string]any{
		"generation": "conversation_v1", "job_id": id, "uid": ref.Owner, "conversation_id": ref.ID,
		"finalization_revision": revision, "finalization_engine": "go", "finalization_owner_epoch": epoch,
		"processing_trigger": string(rules.SyncUpdate), "source_revision": source,
	}
	row := document{
		"finalization_engine": "go", "finalization_owner_epoch": epoch, "finalization_revision": revision,
		"finalization_job_id": id, "sync_content_revision": source, "status": string(rules.Processing),
		"data_protection_level": "enhanced", foldedCustodyField: job,
	}
	want := finalization.Intent{
		Ref: ref, JobID: id, Trigger: rules.SyncUpdate, OwnerEpoch: epoch, Revision: revision, SourceRevision: source,
	}
	if got := plannedSyncIntent(ref, row); got != want {
		t.Fatalf("matching custody = %+v, want %+v", got, want)
	}
	job["processing_trigger"] = string(rules.CaptureEnd)
	if got := plannedSyncIntent(ref, row); got != (finalization.Intent{}) {
		t.Fatalf("custody with a non-sync trigger = %+v, want empty", got)
	}
}

func TestBackfillFoldedSizeBudget(t *testing.T) {
	t.Parallel()
	if err := checkFoldedSize(document{"k": "v"}, document{"n": int64(1)}); err != nil {
		t.Fatalf("small row: %v", err)
	}
	over := strings.Repeat("x", foldedAdmissionBytes)
	if err := checkFoldedSize(document{"blob": over}, nil); !errors.Is(err, ErrFoldedSize) {
		t.Fatalf("over budget: %v, want ErrFoldedSize", err)
	}
	if err := checkFoldedSize(document{"bad": make(chan int)}, nil); !errors.Is(err, ErrFoldedSize) {
		t.Fatalf("unmarshalable row: %v, want ErrFoldedSize", err)
	}
	// One byte under the named budget is admitted; the next byte is not.
	body := strings.Repeat("y", 32)
	row := document{"body": body}
	encoded, err := json.Marshal(row)
	if err != nil {
		t.Fatal(err)
	}
	room := foldedAdmissionBytes - foldedReceiptReserve - max(len(encoded), storedLowerBound(map[string]any(row)))
	if room <= 0 {
		t.Fatalf("fixture already over budget: room %d", room)
	}
	// Equality with the named budget is admitted. One more byte is not.
	row["body"] = body + strings.Repeat("y", room)
	if err := checkFoldedSize(row, nil); err != nil {
		t.Fatalf("at budget: %v", err)
	}
	row["body"] = body + strings.Repeat("y", room+1)
	if err := checkFoldedSize(row, nil); !errors.Is(err, ErrFoldedSize) {
		t.Fatalf("one over budget: %v, want ErrFoldedSize", err)
	}
}

func TestBackfillSyncBindingShape(t *testing.T) {
	t.Parallel()
	now := time.Unix(1_700_000_000, 0).UTC()
	ref := finalization.Ref{Owner: "owner", ID: "conv"}
	intent := finalization.Intent{
		Ref: ref, JobID: "job", Trigger: rules.SyncUpdate, OwnerEpoch: 3, Revision: 5, SourceRevision: 9,
	}
	got := syncBinding(intent, now, "pinned-authority")
	wantTop := document{
		"status": string(rules.Processing), "finalization_engine": "go", "finalization_owner_epoch": int64(3),
		"finalization_job_id": "job", "finalization_revision": int64(5), pinAuthorityField: docstore.DeleteField,
	}
	wantCustody := document{
		"generation": foldedGeneration, "job_id": "job", "uid": ref.Owner, "conversation_id": ref.ID,
		"source_revision": int64(9), "processing_trigger": string(rules.SyncUpdate), "status": queued,
		"finalization_engine": "go", "finalization_owner_epoch": int64(3), "finalization_revision": int64(5),
		"schema_version": int64(1), "created_at": now, "updated_at": now, "dispatch_generation": int64(1),
		pinAuthorityField: "pinned-authority",
	}
	if len(got) != len(wantTop)+1 {
		t.Fatalf("syncBinding() keys = %#v, want %d fields plus custody", got, len(wantTop))
	}
	gotCustody, ok := got[foldedCustodyField].(document)
	if !ok {
		t.Fatalf("syncBinding()[%q] = %T, want document", foldedCustodyField, got[foldedCustodyField])
	}
	gotTop := maps.Clone(got)
	delete(gotTop, foldedCustodyField)
	if !maps.Equal(gotTop, wantTop) {
		t.Fatalf("syncBinding() top = %#v, want %#v", gotTop, wantTop)
	}
	if !maps.Equal(gotCustody, wantCustody) {
		t.Fatalf("syncBinding() custody = %#v, want %#v", gotCustody, wantCustody)
	}
}
