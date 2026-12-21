package pipelinehttpstore

import (
	"encoding/json"
	"os"
	"reflect"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPL1231RecordAdmissionRedrivePreservesRepairEvidence(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/record_admission_redrive.json")
	if err != nil {
		t.Fatal(err)
	}
	var scenario struct {
		RedriveAt int64 `json:"redrive_at"`
		Record    row   `json:"record"`
	}
	if err := json.Unmarshal(raw, &scenario); err != nil {
		t.Fatal(err)
	}

	f := fixture{db: docstoretest.Open(t)}
	const segment = "retained-record"
	path := "batch_pipeline_dev_jobs/" + segment
	scenario.Record["owner_id"] = "u"
	scenario.Record["conversation_id"] = "retained-conversation"
	scenario.Record["segment_id"] = segment
	f.put(t, path, scenario.Record)
	read := func() (row, time.Time) {
		t.Helper()
		doc, err := f.db.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		return doc.Data(), doc.UpdateTime
	}
	want, _ := read()

	request := pipelinehttp.Batch{Action: "requeue-record", Stage: "dev", Leases: []pipelinehttp.Lease{{SegmentID: segment}}}
	storage := Store{DB: f.db.Store, Clock: clock.Fixed{T: time.Unix(scenario.RedriveAt, 0)}}
	call := service(t)
	got, err := storage.Batch(t.Context(), call, request)
	if err != nil || len(got.Accepted) != 1 || got.Accepted[0] != segment {
		t.Fatalf("first redrive: %+v, %v", got, err)
	}

	want["state"] = "record_pending"
	want["available_at"] = float64(scenario.RedriveAt)
	want["merge_pending"] = false
	want["dead_letter_reason"] = nil
	want["record_dead_letter_at"] = nil
	want["record_dead_letter_deadline_at"] = nil
	first, firstUpdate := read()
	if !reflect.DeepEqual(first, want) {
		t.Fatalf("record after redrive: got %#v, want %#v", first, want)
	}

	storage.Clock = clock.Fixed{T: time.Unix(scenario.RedriveAt+60, 0)}
	got, err = storage.Batch(t.Context(), call, request)
	if err != nil || len(got.Accepted) != 0 {
		t.Fatalf("repeated redrive: %+v, %v", got, err)
	}
	again, againUpdate := read()
	if !againUpdate.Equal(firstUpdate) || !reflect.DeepEqual(again, want) {
		t.Fatalf("repeated redrive changed stored record: %#v", again)
	}
}
