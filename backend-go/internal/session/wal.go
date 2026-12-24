package session

import (
	"context"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// WALWitness identifies the conversation and exact stored generation that
// account for part of an incoming upload.
type WALWitness struct {
	Chunk        Chunk
	Conversation string
}

// WALPlan leaves the original manifest alone unless it supplies prior chunks.
// A replay reuses the committed keys without making a new coverage decision.
type WALPlan struct {
	Samples   int
	Remaining []Audio
	Prior     []WALWitness
}

// WALPlanner compares phone uploads under the same owner and upload locks as staging.
type WALPlanner interface {
	PlanWAL(context.Context, queue.Admitting, ObjectStore, string, []Audio, UploadDetails) (WALPlan, error)
}

func (s Intake) stageUpload(ctx context.Context, a queue.Admitting, handle string, chunks []Chunk, input []Audio, d *UploadDetails) ([]Chunk, error) {
	var plan WALPlan
	if s.WAL != nil && d.ContentID != "" && wholeWAL(chunks, d.Keys) {
		var err error
		plan, err = s.WAL.PlanWAL(ctx, a, s.Objects, handle, input, *d)
		if err != nil {
			return nil, err
		}
	}
	if len(plan.Prior) == 0 {
		return chunks, s.stageAll(ctx, a, chunks, input)
	}
	// Keep the public handle computed from the original bytes. Polling, erasure
	// and allowance accounting must follow the actual chunks in custody.
	chunks = nil
	d.Keys = nil
	if plan.Samples > 0 {
		d.Coverage = plan.Prior
	}
	d.TrimmedSamples = plan.Samples
	if len(plan.Remaining) > 0 {
		var err error
		chunks, d.Keys, err = prepareUpload(a.Tenant(), plan.Remaining, nil)
		if err != nil {
			return nil, err
		}
		if err = s.stageAll(ctx, a, chunks, plan.Remaining); err != nil {
			return nil, err
		}
	}
	for _, w := range plan.Prior {
		c := w.Chunk
		if !slices.Contains(d.Keys, c.Key) {
			d.Keys = append(d.Keys, c.Key)
			chunks = append(chunks, c)
		}
	}
	return chunks, nil
}

// A multipart upload must retain the original list of outstanding keys.
// prepareUpload already established membership for every incoming chunk.
func wholeWAL(chunks []Chunk, keys []IdempotencyKey) bool {
	if len(chunks) != len(keys) {
		return false
	}
	seen := make(map[IdempotencyKey]bool, len(chunks))
	for _, c := range chunks {
		seen[c.Key] = true
	}
	return len(seen) == len(keys)
}
