package playbackworker

import (
	"encoding/json"
	"errors"
	"math"
	"os"
	"testing"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func TestArchiveFrameClockParity(t *testing.T) {
	type span struct {
		Start   float64 `json:"start"`
		Offset  int     `json:"offset"`
		Samples int     `json:"samples"`
	}
	var vectors []struct {
		Name       string  `json:"name"`
		SampleRate int     `json:"sample_rate"`
		Frames     []frame `json:"frames"`
		Samples    int     `json:"samples"`
		Gaps       int     `json:"gaps"`
		Spans      []span  `json:"spans"`
		Unrepaired *struct {
			Index int     `json:"index"`
			Start float64 `json:"start"`
		} `json:"unrepaired_frame"`
	}
	data, err := os.ReadFile("testdata/frame_clock_parity.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(data, &vectors); err != nil || len(vectors) == 0 {
		t.Fatalf("invalid frame vectors: %v", err)
	}
	for _, vector := range vectors {
		t.Run(vector.Name, func(t *testing.T) {
			// The Go playback adapter uses this boundary after reading a custody
			// manifest. Zero-sample rows are diagnostic in legacy frame tables.
			parts, err := frameEntries(chunk{}, vector.Frames, vector.SampleRate, false, vector.Gaps, vector.Samples)
			if err != nil || len(parts) != len(vector.Spans) {
				t.Fatalf("frame table yielded %d spans, want %d: %v", len(parts), len(vector.Spans), err)
			}
			for i, want := range vector.Spans {
				got := parts[i]
				if math.Abs(got.stamp-want.Start) > 1e-9 || got.offset != want.Offset ||
					got.count != want.Samples || got.expected != vector.Samples {
					t.Fatalf("span %d: start=%g offset=%d samples=%d total=%d, want %+v total=%d",
						i, got.stamp, got.offset, got.count, got.expected, want, vector.Samples)
				}
			}

			if old := vector.Unrepaired; old != nil {
				invalid := append([]frame(nil), vector.Frames...)
				gap := true
				invalid[old.Index].Start, invalid[old.Index].Gap = &old.Start, &gap
				// Give the ordering check its own verdict by disabling the
				// aggregate gap check for this deliberately unrepaired vector.
				if _, err := frameEntries(chunk{}, invalid, vector.SampleRate, false, -1, vector.Samples); !errors.Is(err, pb.ErrInvalid) {
					t.Fatalf("unrepaired arrival position accepted: %v", err)
				}
			}
		})
	}
}
