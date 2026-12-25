package batchconv

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// A transcript stored in parts keeps every speaker sidecar the encoder seals: Python limits
// them per part (transcriptparts.Prepare does too), never across the conversation. Inline,
// the conversation-wide limit still drops them, as protect_segments does.
func TestSidecarLimitIsPerPartInMultipartTranscripts(t *testing.T) {
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	for _, inParts := range []bool{false, true} {
		segments := make([]any, 300)
		for i := range segments {
			segments[i] = map[string]any{"id": "s" + string(rune('a'+i%26)) + string(rune('a'+i/26)), "text": "words",
				"start": float64(i), "end": float64(i) + 0.5, "provider_speaker": map[string]any{"id": 1, "scope": "final:batch:x"}}
		}
		fields := map[string]any{transcriptField: segments, "data_protection_level": "enhanced"}
		r := encoder{codec: codec, owner: "owner", now: time.Unix(1_766_000_000, 0), summaryLane: "batch", sidecarsPerPart: inParts}
		if _, err := r.protect(fields, map[string]any{"data_protection_level": "enhanced"}); err != nil {
			t.Fatal(err)
		}
		stored, err := reveal(codec, "owner", fields[transcriptField], true)
		if err != nil {
			t.Fatal(err)
		}
		list, isList := stored.([]any)
		if !isList {
			t.Fatalf("stored %T", stored)
		}
		kept := 0
		for _, item := range list {
			if _, sealed := asMap(item)[groupingField]; sealed {
				kept++
			}
		}
		if inParts && kept != len(segments) || !inParts && kept != 0 {
			t.Fatalf("in parts %v: %d of %d sidecars kept", inParts, kept, len(segments))
		}
	}
}
