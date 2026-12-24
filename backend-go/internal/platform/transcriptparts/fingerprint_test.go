package transcriptparts

import (
	"encoding/json"
	"math"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// testdata/python_fingerprints.json is _protect_part then _fingerprint in Python, over parts
// with non-ASCII text, JSON and HTML metacharacters, Python floats and a sealed sidecar.
// testdata/python_fingerprints.py regenerates it.
func TestPythonFingerprints(t *testing.T) {
	data, err := os.ReadFile("testdata/python_fingerprints.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Secret string  `json:"secret"`
		Owner  string  `json:"owner"`
		Now    float64 `json:"now"`
		Cases  []struct {
			Name        string `json:"name"`
			Stored      string `json:"stored"`
			Fingerprint string `json:"fingerprint"`
		} `json:"cases"`
	}
	if err = json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	codec := crypt.New(v.Secret)
	now := time.Unix(int64(v.Now), 0).Add(time.Second)
	for _, tc := range v.Cases {
		dec := json.NewDecoder(strings.NewReader(tc.Stored))
		dec.UseNumber()
		var batch []any
		if err = dec.Decode(&batch); err != nil {
			t.Fatal(err)
		}
		got, printErr := fingerprint(codec, v.Owner, batch, now)
		if printErr != nil || got != tc.Fingerprint {
			t.Errorf("%s: Go fingerprint %s, Python %s (%v)", tc.Name, got, tc.Fingerprint, printErr)
		}
	}
}

func TestPyFloatIsPythonRepr(t *testing.T) {
	for f, want := range map[float64]string{3: "3.0", -0.5: "-0.5", 1e-05: "1e-05", 0.0001: "0.0001", 1e16: "1e+16",
		123456.789: "123456.789", 1e15: "1000000000000000.0", math.Copysign(0, -1): "-0.0", 0: "0.0"} {
		var b strings.Builder
		if err := pyFloat(&b, f); err != nil || b.String() != want {
			t.Errorf("%v: %q, want %q", f, b.String(), want)
		}
	}
}

// A part stays within Python's per-part sidecar limit on its own: a long transcript's other
// parts never take its sidecars away.
func TestSidecarsAreCappedPerPart(t *testing.T) {
	small := []any{map[string]any{"id": "a", groupingField: "sealed"}}
	capSidecars(small)
	if asSegment(small[0])[groupingField] != "sealed" {
		t.Fatal("a part within the limit lost its sidecar")
	}
	large := []any{map[string]any{"id": "a", groupingField: strings.Repeat("x", maxSidecarEncoded)},
		map[string]any{"id": "b", groupingField: "y"}}
	capSidecars(large)
	if _, kept := asSegment(large[1])[groupingField]; kept {
		t.Fatal("a part over the limit kept a sidecar")
	}
}

// A previous part whose stored fingerprint no longer matches (another writer's formula, or
// an expired shadow prediction) is still kept when its stored content is unchanged, so a
// long conversation is never rewritten whole past the write budget or the retirement queue.
func TestUnchangedPartsAreKeptByContent(t *testing.T) {
	codec := crypt.New(vectorSecret)
	first, err := Prepare(codec, vectorOwner, vectorCID, segments(500), nil, printTime)
	if err != nil {
		t.Fatal(err)
	}
	wire := stored(t, first)
	foreign := make([]any, len(first.Live))
	for i := range foreign {
		foreign[i] = strings.Repeat("0", 64)
	}
	wire["fingerprints"], wire["tail_fingerprint"] = foreign, strings.Repeat("0", 64)
	previous, err := Parse(vectorCID, wire)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = previous.Load(codec, vectorOwner, written(t, first, nil)); err != nil {
		t.Fatal(err)
	}
	next, err := Prepare(codec, vectorOwner, vectorCID, segments(560), &previous, printTime)
	if err != nil {
		t.Fatal(err)
	}
	if retired := Retiring(first.Live, next.Live); len(retired) != 0 {
		t.Fatalf("unchanged parts with foreign fingerprints were rewritten: %d retired", len(retired))
	}
}
