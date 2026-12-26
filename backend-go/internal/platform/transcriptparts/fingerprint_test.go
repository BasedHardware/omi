package transcriptparts

import (
	"bytes"
	"encoding/json"
	"os"
	"strconv"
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
	for _, want := range []string{"3.0", "-0.5", "1e-05", "0.0001", "1e+16", "123456.789", "1000000000000000.0", "-0.0", "0.0", "9.999999999999999e-05"} {
		f, err := strconv.ParseFloat(want, 64)
		if err != nil {
			t.Fatal(err)
		}
		var b bytes.Buffer
		if err := pyFloat(&b, f); err != nil || b.String() != want {
			t.Errorf("%v: %q, want %q", f, b.String(), want)
		}
	}
}

// capSidecars keeps or drops a part's sidecars exactly where Python's protect_segments does:
// the cases are Python's own decisions at and around the 64 KiB plaintext limit
// (testdata/python_fingerprints.json sidecar_caps), sealed here as prepareSegments seals them.
func TestSidecarCapsMatchPython(t *testing.T) {
	data, err := os.ReadFile("testdata/python_fingerprints.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Secret string `json:"secret"`
		Owner  string `json:"owner"`
		Caps   []struct {
			Name     string   `json:"name"`
			Payloads []string `json:"payloads"`
			Kept     bool     `json:"kept"`
		} `json:"sidecar_caps"`
	}
	if err = json.Unmarshal(data, &v); err != nil || len(v.Caps) < 3 {
		t.Fatalf("sidecar cap vectors: %v", err)
	}
	codec := crypt.New(v.Secret)
	for _, tc := range v.Caps {
		batch := make([]any, len(tc.Payloads))
		for i, payload := range tc.Payloads {
			var record map[string]any
			if err = json.Unmarshal([]byte(payload), &record); err != nil {
				t.Fatal(err)
			}
			sealed, sealErr := codec.Seal(v.Owner, []byte(payload))
			if sealErr != nil {
				t.Fatal(sealErr)
			}
			batch[i] = map[string]any{"id": record["id"], groupingField: sealed}
		}
		batch = capSidecars(codec, v.Owner, batch)
		kept := true
		for _, item := range batch {
			if _, sealed := asSegment(item)[groupingField]; !sealed {
				kept = false
			}
		}
		if kept != tc.Kept {
			t.Errorf("%s: Go kept=%v, Python kept=%v", tc.Name, kept, tc.Kept)
		}
	}
}

// The sealed-size and count limits hold on their own, and a part within every limit keeps
// its sidecars: a long transcript's other parts never take them away.
func TestSidecarsAreCappedPerPart(t *testing.T) {
	codec := crypt.New(vectorSecret)
	seal := func(id string, pad int) map[string]any {
		payload, err := json.Marshal(map[string]any{"id": id, "values": map[string]any{"provider_speaker": strings.Repeat("x", pad)}})
		if err != nil {
			t.Fatal(err)
		}
		sealed, err := codec.Seal(vectorOwner, payload)
		if err != nil {
			t.Fatal(err)
		}
		return map[string]any{"id": id, groupingField: sealed}
	}
	small := []any{seal("a", 100)}
	small = capSidecars(codec, vectorOwner, small)
	if asSegment(small[0])[groupingField] == nil {
		t.Fatal("a part within every limit lost its sidecar")
	}
	// Opaque sealed text past 96 KiB is dropped even though it does not open.
	large := []any{map[string]any{"id": "a", groupingField: strings.Repeat("x", maxSidecarEncoded)},
		map[string]any{"id": "b", groupingField: "y"}}
	large = capSidecars(codec, vectorOwner, large)
	if _, kept := asSegment(large[1])[groupingField]; kept {
		t.Fatal("a part over the sealed-size limit kept a sidecar")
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
