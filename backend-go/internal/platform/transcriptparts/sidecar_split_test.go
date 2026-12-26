package transcriptparts

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// A batch over the sidecar limits whole but within them once split for size keeps every
// sidecar, as Python's prepare_write does (testdata/python_fingerprints.json sidecar_split):
// each half is limited again from the original batch, not from the whole batch's capped copy.
func TestSplitPartsKeepSidecarsPythonKeeps(t *testing.T) {
	data, err := os.ReadFile("testdata/python_fingerprints.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Secret string `json:"secret"`
		Owner  string `json:"owner"`
		Split  struct {
			Segments int `json:"segments"`
			Blocks   int `json:"blocks"`
			Pad      int `json:"pad"`
			Parts    []struct {
				Segments int  `json:"segments"`
				Kept     bool `json:"kept"`
			} `json:"parts"`
		} `json:"sidecar_split"`
	}
	if err = json.Unmarshal(data, &v); err != nil || len(v.Split.Parts) < 2 {
		t.Fatalf("sidecar split vector: %v", err)
	}
	codec := crypt.New(v.Secret)
	batch := make([]any, v.Split.Segments)
	for i := range batch {
		var text strings.Builder
		for j := range v.Split.Blocks {
			sum := sha256.Sum256(fmt.Appendf(nil, "%d:%d", i, j))
			text.WriteString(hex.EncodeToString(sum[:]))
		}
		id := fmt.Sprintf("s%d", i)
		// The record protect_segments seals, as Python's json.dumps writes it.
		record := fmt.Sprintf(`{"id": %q, "values": {"provider_speaker": {"id": %d, "scope": "final:batch:split", "pad": %q}}}`,
			id, i, strings.Repeat("x", v.Split.Pad))
		sealed, sealErr := codec.Seal(v.Owner, []byte(record))
		if sealErr != nil {
			t.Fatal(sealErr)
		}
		batch[i] = map[string]any{"id": id, "text": text.String(), "speaker": "SPEAKER_00", "speaker_id": 0, "is_user": false,
			"start": float64(i), "end": float64(i) + 0.5, "person_id": nil, groupingField: sealed}
	}
	if whole := capSidecars(codec, v.Owner, batch); asSegment(whole[0])[groupingField] != nil {
		t.Fatal("the whole batch is within the sidecar limits; the vector tests nothing")
	}
	aad := AAD(v.Owner, "split-conversation")
	parts, err := cut(codec, v.Owner, aad, [][]any{batch}, time.Unix(1_766_000_000, 0))
	if err != nil {
		t.Fatal(err)
	}
	if len(parts) != len(v.Split.Parts) {
		t.Fatalf("Go cut %d parts, Python %d", len(parts), len(v.Split.Parts))
	}
	for i, p := range parts {
		stored, _, openErr := openPart(codec, v.Owner, aad, p.blob, maxDecodedPart)
		if openErr != nil {
			t.Fatal(openErr)
		}
		kept := true
		for _, item := range stored {
			if _, sealed := asSegment(item)[groupingField]; !sealed {
				kept = false
			}
		}
		if want := v.Split.Parts[i]; len(stored) != want.Segments || kept != want.Kept {
			t.Errorf("part %d: Go %d segments kept=%v, Python %d kept=%v", i, len(stored), kept, want.Segments, want.Kept)
		}
	}
	if asSegment(batch[0])[groupingField] == nil {
		t.Fatal("cutting changed the caller's segments")
	}
}
