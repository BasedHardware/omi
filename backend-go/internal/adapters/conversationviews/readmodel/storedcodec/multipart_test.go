package storedcodec

import (
	"encoding/base64"
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// multipartVectors is testdata/multipart_vectors.json, written by testdata/multipart_vectors.py
// from Python's current writer (transcript_multipart.prepare_write, owner_encrypted_binary_v2)
// and judged by Python's Manifest.decode. The secret in it is synthetic.
type multipartVectors struct {
	Secret string `json:"secret"`
	Cases  []struct {
		Name     string          `json:"name"`
		Owner    string          `json:"owner"`
		Manifest json.RawMessage `json:"manifest"`
		Parts    json.RawMessage `json:"parts"`
		Python   json.RawMessage `json:"python_segments"`
	} `json:"cases"`
}

// fromWire turns the vector file's JSON into docstore-shaped values: {"bytes_b64": …} is
// []byte, integers int64, other numbers float64.
func fromWire(t *testing.T, raw json.RawMessage) any {
	t.Helper()
	v, err := loadJSON(raw)
	if err != nil {
		t.Fatal(err)
	}
	return unwire(t, v)
}

func unwire(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case map[string]any:
		if b64, ok := x["bytes_b64"].(string); ok && len(x) == 1 {
			b, err := base64.StdEncoding.DecodeString(b64)
			if err != nil {
				t.Fatal(err)
			}
			return b
		}
		for k, item := range x {
			x[k] = unwire(t, item)
		}
	case []any:
		for i, item := range x {
			x[i] = unwire(t, item)
		}
	}
	return v
}

func TestMultipartAgainstPythonWriter(t *testing.T) {
	data, err := os.ReadFile("testdata/multipart_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors multipartVectors
	if err := json.Unmarshal(data, &vectors); err != nil {
		t.Fatal(err)
	}
	c := crypt.New(vectors.Secret)
	if len(vectors.Cases) != 9 {
		t.Fatalf("got %d cases, want 9", len(vectors.Cases))
	}
	for _, tc := range vectors.Cases {
		t.Run("storedcodec-multipart-python-"+tc.Name, func(t *testing.T) {
			m, ok := fromWire(t, tc.Manifest).(map[string]any)
			parts, ok2 := fromWire(t, tc.Parts).([]any)
			if !ok || !ok2 {
				t.Fatal("malformed vector")
			}
			fields := map[string]any{"data_protection_level": "enhanced", "transcript_segments": m, "transcript_segments_compressed": true}
			got := Transcript(c, tc.Owner, fields, func(map[string]any) ([]any, error) { return parts, nil })
			want, isList := fromWire(t, tc.Python).([]any)
			if !isList {
				if got.Outcome != outcomeUnavailable || got.Segments != nil {
					t.Fatalf("Python raises; got %s with %d segments", got.Outcome, len(got.Segments))
				}
				return
			}
			if got.Form != formMultipart || got.Outcome != outcomeOK || !same(got.Segments, want) {
				t.Fatalf("got %s/%s with %d segments, want ok with %d", got.Form, got.Outcome, len(got.Segments), len(want))
			}
		})
	}
}

// TestMultipartPartEnds: Python's MultipartSegments keeps each part's cumulative end so
// reveal_segments applies its sidecar limits per part. prepare_write cuts 200 segments into
// two parts of 96 and a tail of 8.
func TestMultipartPartEnds(t *testing.T) {
	data, err := os.ReadFile("testdata/multipart_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors multipartVectors
	if err := json.Unmarshal(data, &vectors); err != nil {
		t.Fatal(err)
	}
	tc := vectors.Cases[0]
	m, ok := fromWire(t, tc.Manifest).(map[string]any)
	parts, ok2 := fromWire(t, tc.Parts).([]any)
	if tc.Name != "valid" || !ok || !ok2 {
		t.Fatal("malformed vector")
	}
	got := Transcript(crypt.New(vectors.Secret), tc.Owner, map[string]any{"transcript_segments": m},
		func(map[string]any) ([]any, error) { return parts, nil })
	if len(got.PartEnds) != 3 || got.PartEnds[0] != 96 || got.PartEnds[1] != 192 || got.PartEnds[2] != 200 {
		t.Fatalf("got part ends %v, want [96 192 200]", got.PartEnds)
	}
	if inline := Transcript(codec, owner, map[string]any{"transcript_segments": segments()}, nil); inline.PartEnds != nil {
		t.Fatalf("inline form set part ends %v", inline.PartEnds)
	}
}

func TestBodyAADMatchesPython(t *testing.T) {
	// json.dumps(['omi_transcript_parts_v1', 'owner_encrypted_binary_v2', 'u', 'c<é"1\n😀'],
	// separators=(',', ':'))
	want := "[\"omi_transcript_parts_v1\",\"owner_encrypted_binary_v2\",\"u\",\"c<\\u00e9\\\"1\\n\\ud83d\\ude00\"]"
	if got := string(MultipartAAD("u", "c<é\"1\n😀")); got != want {
		t.Fatalf("got %s, want %s", got, want)
	}
}

// TestGoWrittenPartsReadByAPIReader: the API reader opens what the Go session writer
// stores (platform/transcriptparts/testdata/go_written_vectors.json, also read by Python in
// backend/tests/unit/test_go_written_multipart_transcript.py).
func TestGoWrittenPartsReadByAPIReader(t *testing.T) {
	data, err := os.ReadFile("../../../../platform/transcriptparts/testdata/go_written_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Secret   string          `json:"secret"`
		Owner    string          `json:"owner"`
		Manifest json.RawMessage `json:"manifest"`
		Parts    []string        `json:"parts_b64"`
		Segments json.RawMessage `json:"segments"`
	}
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	m, ok := fromWire(t, v.Manifest).(map[string]any)
	want, isList := fromWire(t, v.Segments).([]any)
	if !ok || !isList {
		t.Fatal("malformed vector")
	}
	var parts []any
	for _, encoded := range v.Parts {
		blob, err := base64.StdEncoding.DecodeString(encoded)
		if err != nil {
			t.Fatal(err)
		}
		parts = append(parts, blob)
	}
	fields := map[string]any{"data_protection_level": "enhanced", "transcript_segments": m, "transcript_segments_compressed": true}
	got := Transcript(crypt.New(v.Secret), v.Owner, fields, func(map[string]any) ([]any, error) { return parts, nil })
	if got.Form != formMultipart || got.Outcome != outcomeOK || !same(got.Segments, want) {
		t.Fatalf("got %s/%s with %d segments, want ok with %d", got.Form, got.Outcome, len(got.Segments), len(want))
	}
}
