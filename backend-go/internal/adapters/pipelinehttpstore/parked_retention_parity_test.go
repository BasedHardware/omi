package pipelinehttpstore

import (
	"encoding/json"
	"os"
	"reflect"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// TestPL1134ParkedAudioRedrive exercises the same persisted inputs as the
// Python RecoveryStore test through the replacement adapter's fenced write.
func TestPL1134ParkedAudioRedrive(t *testing.T) {
	raw, err := os.ReadFile("testdata/parked_retention.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors struct {
		Now   int64
		Cases []struct {
			Name    string
			Job     row
			Requeue bool
		}
	}
	if err := json.Unmarshal(raw, &vectors); err != nil {
		t.Fatal(err)
	}
	if len(vectors.Cases) == 0 {
		t.Fatal("no parked-audio parity vectors")
	}

	req := pipelinehttp.Batch{Action: "requeue-quarantined", Stage: "dev", Leases: []pipelinehttp.Lease{{SegmentID: "parked"}}}
	for _, tc := range vectors.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			ctx := t.Context()
			db := docstoretest.Open(t)
			store := Store{DB: db.Store, Clock: clock.Fixed{T: time.Unix(vectors.Now, 0)}}
			ref := db.Raw.Doc("batch_pipeline_dev_jobs/parked")
			job := row{
				"segment_id": "parked", "owner_id": "owner", "owner_key": "0123456789abcdef",
				"priority": int64(1), "state": "quarantine_parked",
				"recovery_state": "parked", "quarantine_parked_at": int64(1),
				"quarantine_reason": "worker_failed", "merge_pending": false,
			}
			for key, value := range tc.Job {
				job[key] = value
			}
			if _, err := ref.Set(ctx, job); err != nil {
				t.Fatal(err)
			}
			before, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			got, err := store.Batch(ctx, service(t), req)
			var want []string
			if tc.Requeue {
				want = []string{"parked"}
			}
			if err != nil || !slices.Equal(got.Accepted, want) {
				t.Fatalf("accepted %v, want requeue=%t: %v", got.Accepted, tc.Requeue, err)
			}
			after, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			if !tc.Requeue {
				if !after.UpdateTime.Equal(before.UpdateTime) || !reflect.DeepEqual(after.Data(), before.Data()) {
					t.Fatal("refused redrive mutated the parked row")
				}
				return
			}
			saved := after.Data()
			if saved["state"] != "ready" || saved["merge_pending"] != true || saved["audio_uri"] != job["audio_uri"] {
				t.Fatal("redrive did not requeue the same audio receipt")
			}
			for _, marker := range []string{"recovery_state", "quarantine_parked_at"} {
				if _, found := saved[marker]; found {
					t.Fatalf("redrive kept the %s park marker", marker)
				}
			}
			queue, err := db.Raw.Doc("batch_pipeline_dev_queues/1_0123456789abcdef").Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			if queue.Data()["head"] != "parked" || queue.Data()["tail"] != "parked" {
				t.Fatal("redrive did not enqueue the same job once")
			}
			got, err = store.Batch(ctx, service(t), req)
			if err != nil || len(got.Accepted) != 0 {
				t.Fatalf("duplicate redrive accepted %v: %v", got.Accepted, err)
			}
			replayed, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			if !replayed.UpdateTime.Equal(after.UpdateTime) || !reflect.DeepEqual(replayed.Data(), saved) {
				t.Fatal("duplicate redrive changed the settled row")
			}
		})
	}
}
