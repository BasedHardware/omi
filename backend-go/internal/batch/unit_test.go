package batch

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestGPUJobIdentityRoundTrip(t *testing.T) {
	for _, kind := range Kinds() {
		job, err := NewJob(Job{Kind: kind, OwnerID: "owner", Epoch: 2, SegmentID: "segment"})
		if err != nil || job.Key != "bc:5:owner:2:segment" {
			t.Fatalf("GPU job identity: %v %v", job, err)
		}
		decoded, err := DecodeJob(queue.Job{Kind: job.Kind, Tenant: job.Tenant, Subject: job.Subject, Format: job.Format, Meta: job.Meta})
		if err != nil || decoded.Kind != kind || decoded.OwnerID != "owner" || decoded.Epoch != 2 || decoded.SegmentID != "segment" {
			t.Fatalf("decoded job: %v %v", decoded, err)
		}
	}
}
