package batchfollow

import (
	"context"
	"errors"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const samplesPerSecond = 16_000

// PCMSource authenticates the staged artifact and decodes it to PCM16 / 16 kHz
// mono. Its authentication binds the owner's admitted unit and exact generation.
type PCMSource interface {
	LoadPCM(ctx context.Context, g queue.Guarded, plan AudioPlan) ([]byte, error)
}

// PCMChunk contains only the selected range's bytes, which stay in memory.
type PCMChunk struct {
	Source             batch.ObjectRef
	Target, Protection string
	Timestamp          float64
	Samples            []byte
}

// PCMChunkSink writes the existing private-cloud Opus format with a stable
// timestamp key and generation preconditions. It must refuse revoked writes.
type PCMChunkSink interface {
	PutPCM(ctx context.Context, g queue.Guarded, chunk PCMChunk) (batch.ObjectRef, error)
}

// ManifestSource rebuilds a Python-compatible playback file list from all the
// current authorized storage inventory, including earlier uploads.
type ManifestSource interface {
	Manifest(ctx context.Context, g queue.Guarded, target string) ([]map[string]any, error)
}

// RangeAudio materializes the legacy full/partial policy while delegating
// authenticated rendition codecs to their owning platform boundary.
type RangeAudio struct {
	ManifestSource
	Source PCMSource
	Sink   PCMChunkSink
}

var errAudioRange = errors.New("batch follow-up: invalid audio range")

// Stage copies only the sample-aligned retained intervals. A partial segment
// ending beyond the staged source is clipped to the bytes that were captured.
func (r RangeAudio) Stage(ctx context.Context, g queue.Guarded, plan AudioPlan) ([]batch.ObjectRef, error) {
	if err := g.Err(); err != nil {
		return nil, err
	}
	if plan.Owner != g.Tenant() || r.Source == nil || r.Sink == nil || plan.Source.Generation < 1 {
		return nil, ErrConfiguration
	}
	pcm, err := r.Source.LoadPCM(ctx, g, plan)
	if err != nil {
		return nil, err
	}
	if len(pcm)%2 != 0 {
		return nil, errAudioRange
	}
	refs := make([]batch.ObjectRef, 0, len(plan.Ranges))
	for _, span := range plan.Ranges {
		selected, err := slicePCM(pcm, span)
		if err != nil {
			return nil, err
		}
		if len(selected) == 0 {
			continue
		}
		ref, err := r.Sink.PutPCM(ctx, g, PCMChunk{plan.Source, plan.Target, plan.Protection, span.Timestamp, selected})
		if err != nil {
			return nil, objectGone(err)
		}
		refs = append(refs, ref)
	}
	return refs, nil
}

func slicePCM(pcm []byte, span AudioRange) ([]byte, error) {
	if !finite(span.Start) || !finite(span.End) || !finite(span.Timestamp) || span.Start > span.End {
		return nil, errAudioRange
	}
	total := float64(len(pcm) / 2)
	first := int(max(0, min(total, span.Start*samplesPerSecond)))
	last := int(max(0, min(total, span.End*samplesPerSecond)))
	return pcm[2*first : 2*last], nil
}

func finite(v float64) bool { return !math.IsInf(v, 0) && !math.IsNaN(v) }
