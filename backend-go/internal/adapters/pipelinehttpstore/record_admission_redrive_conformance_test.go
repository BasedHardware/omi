package pipelinehttpstore

import (
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPL1231RecordAdmissionRedrivePreservesRepairEvidence(t *testing.T) {
	raw, readErr := os.ReadFile("../../../../backend/tests/fixtures/record_admission_redrive.json")
	if readErr != nil {
		t.Fatal(readErr)
	}
	var scenario struct {
		RedriveAt int64 `json:"redrive_at"`
		Record    row   `json:"record"`
	}
	if decodeErr := json.Unmarshal(raw, &scenario); decodeErr != nil {
		t.Fatal(decodeErr)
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
		doc, getErr := f.db.Raw.Doc(path).Get(t.Context())
		if getErr != nil {
			t.Fatal(getErr)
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
	wantJSON, encodeErr := canonical(want)
	if encodeErr != nil {
		t.Fatal(encodeErr)
	}
	assertRecord := func(record row) {
		t.Helper()
		gotJSON, compareErr := canonical(record)
		if compareErr != nil || gotJSON != wantJSON {
			t.Fatalf("stored record: got %s, want %s (encode error: %v)", gotJSON, wantJSON, compareErr)
		}
	}
	first, firstUpdate := read()
	assertRecord(first)

	storage.Clock = clock.Fixed{T: time.Unix(scenario.RedriveAt+60, 0)}
	got, err = storage.Batch(t.Context(), call, request)
	if err != nil || len(got.Accepted) != 0 {
		t.Fatalf("repeated redrive: %+v, %v", got, err)
	}
	again, againUpdate := read()
	if !againUpdate.Equal(firstUpdate) {
		t.Fatalf("repeated redrive changed stored record: %#v", again)
	}
	assertRecord(again)
}
