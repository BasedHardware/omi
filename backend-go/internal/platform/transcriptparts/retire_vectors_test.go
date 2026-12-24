package transcriptparts

import (
	"encoding/base64"
	"encoding/json"
	"maps"
	"os"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// queuedAt stands for the server timestamp Go writes into a retirement marker.
const queuedAt = "SERVER_TIMESTAMP"

type retireVectors struct {
	goVectors
	// Retired names the parts the late line replaced, every one queued in Marker.
	Retired []string       `json:"retired"`
	Marker  map[string]any `json:"marker"`
}

// A late line replaces a sealed part. The vector holds the parent after that write, every
// part blob ever written (live and replaced) and the marker as Go stages it, for Python's
// sweep test (backend/tests/integration/test_go_written_retirement_firestore.py).
func TestGoWrittenRetirementVector(t *testing.T) {
	codec := crypt.New(vectorSecret)
	first, err := Prepare(codec, vectorOwner, vectorCID, segments(300), nil, printTime)
	if err != nil {
		t.Fatal(err)
	}
	previous, err := Parse(vectorCID, stored(t, first))
	if err != nil {
		t.Fatal(err)
	}
	late := slices.Insert(segments(300), 4, any(map[string]any{"id": "late", "text": "late words", "start": json.Number("3.5"),
		"end": json.Number("3.9"), "speaker": "SPEAKER_01", "speaker_id": json.Number("1"), "is_user": false}))
	next, err := Prepare(codec, vectorOwner, vectorCID, late, &previous, printTime)
	if err != nil {
		t.Fatal(err)
	}
	retired := Retiring(first.Live, next.Live)
	marker, err := PlanMarker(nil, retired, queuedAt)
	if err != nil || len(retired) == 0 {
		t.Fatalf("late line retired %v: %v", retired, err)
	}
	all := maps.Clone(first.Blobs)
	maps.Copy(all, next.Blobs)
	if os.Getenv("TRANSCRIPTPARTS_WRITE_VECTORS") == "1" {
		manifest, marshalErr := json.Marshal(toWire(next.Manifest))
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		var v retireVectors
		v.Secret, v.Owner, v.CID, v.Manifest, v.Expected, v.Tracked = vectorSecret, vectorOwner, vectorCID, manifest, late, Tracked(next.Live)
		v.Retired, v.Marker = retired, marker
		for _, key := range slices.Sorted(maps.Keys(all)) {
			v.Parts = append(v.Parts, base64.StdEncoding.EncodeToString(all[key]))
		}
		out, marshalErr := json.MarshalIndent(v, "", " ")
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		if err = os.WriteFile("testdata/go_written_retirement.json", append(out, '\n'), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	data, err := os.ReadFile("testdata/go_written_retirement.json")
	if err != nil {
		t.Fatal(err)
	}
	var v retireVectors
	if err = json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Retired) == 0 || len(v.Parts) != len(all) {
		t.Fatalf("vector holds %d parts for %d retired", len(v.Parts), len(v.Retired))
	}
	queued, isMap := v.Marker["parts"].(map[string]any)
	if !isMap || len(queued) != len(v.Retired) || v.Marker[dueField] != queuedAt {
		t.Fatalf("vector marker %v", v.Marker)
	}
}
