package transcriptparts

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestReadCompressedSegments(t *testing.T) {
	codec := crypt.New(vectorSecret)
	for _, enhanced := range []bool{false, true} {
		raw, err := codec.ProtectJSON(vectorOwner, []byte(`[{"text":"speech","start":1.25}]`), enhanced)
		if err != nil {
			t.Fatal(err)
		}
		row := map[string]any{"transcript_segments": raw, "transcript_segments_compressed": true}
		lines, err := ReadTenantSegments(nil, codec, vectorOwner, vectorCID, row)
		if err != nil || len(lines) != 1 {
			t.Fatalf("enhanced=%v: got %v, %v", enhanced, lines, err)
		}
		line, isMap := lines[0].(map[string]any)
		if !isMap {
			t.Fatalf("not a speech segment: %v", lines[0])
		}
		if start, ok := Number(line["start"]); !ok || start != 1.25 || line["text"] != "speech" {
			t.Fatalf("decoded line %v", line)
		}
		if enhanced {
			if _, err := ReadTenantSegments(nil, codec, "another-owner", vectorCID, row); err == nil {
				t.Fatal("wrong owner returned a successful read")
			}
		}
	}
}
