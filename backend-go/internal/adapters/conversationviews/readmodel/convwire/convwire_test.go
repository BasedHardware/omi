package convwire

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"maps"
	"math"
	"os"
	"slices"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// oracleCase is one entry of testdata/oracle.json, written by testdata/oracle.py from the
// Python models: synthetic rows and the bytes FastAPI wrote for them, or its exception.
type oracleCase struct {
	Name            string            `json:"name"`
	Kind            string            `json:"kind"`
	Rows            []json.RawMessage `json:"rows"`
	Wire            *string           `json:"wire"`
	Error           string            `json:"error"`
	GoRefuses       string            `json:"go_refuses"`
	ModelDumpAgrees *bool             `json:"model_dump_agrees"`
}

func loadOracle(t *testing.T) []oracleCase {
	t.Helper()
	raw, err := os.ReadFile("testdata/oracle.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []oracleCase
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	return cases
}

func decodeRows(t *testing.T, c oracleCase) []readmodel.Served {
	t.Helper()
	rows := make([]readmodel.Served, len(c.Rows))
	for i, raw := range c.Rows {
		v, err := decodeValue(raw)
		if err != nil {
			t.Fatalf("%s row %d: %v", c.Name, i, err)
		}
		m, ok := v.(map[string]any)
		if !ok {
			t.Fatalf("%s row %d: not a map", c.Name, i)
		}
		rows[i] = m
	}
	return rows
}

func run(c oracleCase, rows []readmodel.Served) (json.RawMessage, error) {
	switch c.Kind {
	case "list":
		return EncodeList(rows, nil)
	case "compact-list":
		return EncodeCompactList(rows, nil)
	}
	return Encode(rows[0], nil)
}

// TestOracle scores every recorded case: the same JSON as Python after canonicalization (key
// order; number tokens kept as written, so 5 and 5.0 differ), an error where Python raised,
// and ErrUnproven where Go refuses on purpose.
func TestOracle(t *testing.T) {
	cases := loadOracle(t)
	if len(cases) < 60 {
		t.Fatalf("%d cases, want at least 60", len(cases))
	}
	exact := 0
	for _, c := range cases {
		got, err := run(c, decodeRows(t, c))
		switch {
		case c.GoRefuses != "":
			if !errors.Is(err, ErrUnproven) {
				t.Errorf("%s: want ErrUnproven (%s), got %v", c.Name, c.GoRefuses, err)
			}
		case c.Error != "":
			if !errors.Is(err, ErrInvalid) {
				t.Errorf("%s: Python raised %s, want ErrInvalid, got %v (wrote %s)", c.Name, c.Error, err, got)
			}
		case err != nil:
			t.Errorf("%s: %v", c.Name, err)
		case canonical(t, got) != canonical(t, []byte(*c.Wire)):
			t.Errorf("%s:\n go %s\npy  %s", c.Name, canonical(t, got), canonical(t, []byte(*c.Wire)))
		case bytes.Equal(got, []byte(*c.Wire)):
			exact++
		}
	}
	t.Logf("%d cases, %d byte-equal before canonicalization", len(cases), exact)
}

// canonical sorts object keys and keeps every leaf (string, number, literal) byte for byte as
// written, so only key order is forgiven: Go cannot know the stored order of an Any dict.
func canonical(t *testing.T, raw []byte) string {
	t.Helper()
	var b bytes.Buffer
	if err := canonicalTo(&b, bytes.TrimSpace(raw)); err != nil {
		t.Fatalf("invalid JSON %q: %v", raw, err)
	}
	return b.String()
}

func canonicalTo(b *bytes.Buffer, raw []byte) error {
	switch {
	case len(raw) > 0 && raw[0] == '{':
		var m map[string]json.RawMessage
		if err := json.Unmarshal(raw, &m); err != nil {
			return err
		}
		keys := make([]string, 0, len(m))
		for key := range m {
			keys = append(keys, key)
		}
		slices.Sort(keys)
		b.WriteByte('{')
		for i, key := range keys {
			if i > 0 {
				b.WriteByte(',')
			}
			k, err := json.Marshal(key)
			if err != nil {
				return err
			}
			b.Write(k)
			b.WriteByte(':')
			if err := canonicalTo(b, bytes.TrimSpace(m[key])); err != nil {
				return err
			}
		}
		b.WriteByte('}')
	case len(raw) > 0 && raw[0] == '[':
		var items []json.RawMessage
		if err := json.Unmarshal(raw, &items); err != nil {
			return err
		}
		b.WriteByte('[')
		for i, item := range items {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := canonicalTo(b, bytes.TrimSpace(item)); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	default:
		if !json.Valid(raw) {
			return errors.New("invalid leaf")
		}
		b.Write(raw)
	}
	return nil
}

// TestEveryFieldProven fails for any field of any model under Conversation that no passing
// case sets to a non-null value: such a field's validation and serialization are unproven.
func TestEveryFieldProven(t *testing.T) {
	covered := map[string]bool{}
	for _, c := range loadOracle(t) {
		if c.Wire == nil {
			continue
		}
		for _, row := range decodeRows(t, c) {
			cover(&typ{kind: kindModel, model: "Conversation"}, map[string]any(row), covered)
		}
	}
	for _, name := range reachableModels() {
		m := modelSchema(name)
		for _, f := range m.fields {
			if !covered[name+"."+f.name] && !skipValidation(name, f.name) {
				t.Errorf("%s.%s: no passing case sets it", name, f.name)
			}
		}
	}
}

func cover(t *typ, v any, covered map[string]bool) {
	if v == nil {
		return
	}
	if t.kind == kindOptional {
		cover(t.elem, v, covered)
		return
	}
	if items, ok := v.([]any); ok && t.kind == kindList {
		for _, item := range items {
			cover(t.elem, item, covered)
		}
		return
	}
	data, ok := v.(map[string]any)
	if !ok {
		return
	}
	if t.kind == kindDict && t.elem != nil {
		for _, item := range data {
			cover(t.elem, item, covered)
		}
	}
	if t.kind != kindModel {
		return
	}
	for _, f := range modelSchema(t.model).fields {
		if value, ok := data[f.name]; ok && value != nil {
			covered[t.model+"."+f.name] = true
			cover(f.t, value, covered)
		}
	}
}

func reachableModels() []string {
	seen := map[string]bool{}
	var walk func(t *typ)
	walk = func(t *typ) {
		if t == nil {
			return
		}
		if t.kind == kindModel && !seen[t.model] {
			seen[t.model] = true
			for _, f := range modelSchema(t.model).fields {
				walk(f.t)
			}
		}
		walk(t.elem)
	}
	walk(&typ{kind: kindModel, model: "Conversation"})
	names := make([]string, 0, len(seen))
	for name := range seen {
		names = append(names, name)
	}
	slices.Sort(names)
	return names
}

// TestHooksPorted fails when a Python model gains a validator or serializer this package
// has not ported (Encode would answer ErrUnproven for every row).
func TestHooksPorted(t *testing.T) {
	for _, name := range reachableModels() {
		for _, hook := range modelSchema(name).hooks {
			if !ported(name + "." + hook) {
				t.Errorf("%s.%s is not ported", name, hook)
			}
		}
	}
}

func TestRefusesGoTypesDocstoreDoesNotProduce(t *testing.T) {
	row := readmodel.Served{
		"id": "c", "created_at": time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC), "started_at": nil,
		"finished_at": nil, "structured": map[string]any{}, "suggested_summarization_apps": []string{"a"},
	}
	if _, err := Encode(row, nil); !errors.Is(err, ErrUnproven) {
		t.Fatalf("want ErrUnproven for []string, got %v", err)
	}
}

// TestReceiptSpeakerIDGoInt covers a receipt built in Go with an int speaker_id, which the
// oracle's int64 decoding cannot produce.
func TestReceiptSpeakerIDGoInt(t *testing.T) {
	receipt := map[string]any{"segments": map[string]any{
		"s": map[string]any{"speaker_id": 4, "rejection": map[string]any{"kind": "not_a_person"}},
	}}
	got, err := projectExcludedSpeakers(map[string]any{"manual_speaker_assignments": receipt})
	if err != nil {
		t.Fatal(err)
	}
	if ids, ok := got["excluded_speakers"].([]any); !ok || len(ids) != 1 || ids[0] != int64(4) {
		t.Fatalf("excluded_speakers = %v", got["excluded_speakers"])
	}
}

func TestFormatFloat(t *testing.T) {
	for in, want := range map[float64]string{
		1: "1.0", 0.1: "0.1", 1e-5: "0.00001", 1e16: "1e16", 1e15: "1000000000000000.0",
		2.5e-7: "2.5e-7", 123456789.123: "123456789.123", 5e-324: "5e-324", 1.5e300: "1.5e300",
		-2.5: "-2.5", 1e-4: "0.0001", 1.25e-5: "0.0000125", 1.7976931348623157e308: "1.7976931348623157e308",
	} {
		if got, _ := formatFloat(in); got != want {
			t.Errorf("formatFloat(%v) = %s, want %s", in, got, want)
		}
	}
	if got, _ := formatFloat(math.Copysign(0, -1)); got != "-0.0" {
		t.Errorf("negative zero: %s", got)
	}
	if _, ok := formatFloat(math.NaN()); ok {
		t.Error("NaN must serialize as null")
	}
}

// decodeValue reads the Firestore REST Value encoding the oracle writes (the tap format).
// timestampValue may carry an offset other than Z; it decodes to a time.Time in that zone.
func decodeValue(raw json.RawMessage) (any, error) {
	var v map[string]json.RawMessage
	if err := json.Unmarshal(raw, &v); err != nil {
		return nil, err
	}
	for key, body := range v {
		switch key {
		case "nullValue":
			return none(), nil
		case "booleanValue":
			var b bool
			return b, json.Unmarshal(body, &b)
		case "integerValue":
			var s string
			if err := json.Unmarshal(body, &s); err != nil {
				return nil, err
			}
			return strconv.ParseInt(s, 10, 64)
		case "doubleValue":
			return decodeDouble(body)
		case "stringValue":
			var s string
			return s, json.Unmarshal(body, &s)
		case "bytesValue":
			var s string
			if err := json.Unmarshal(body, &s); err != nil {
				return nil, err
			}
			return base64.StdEncoding.DecodeString(s)
		case "timestampValue":
			var s string
			if err := json.Unmarshal(body, &s); err != nil {
				return nil, err
			}
			return time.Parse(time.RFC3339Nano, s)
		case "mapValue":
			return decodeMap(body)
		case "arrayValue":
			return decodeArray(body)
		}
	}
	return nil, errors.New("unknown value")
}

func decodeDouble(body json.RawMessage) (any, error) {
	var s string
	if json.Unmarshal(body, &s) == nil {
		switch s {
		case "NaN":
			return math.NaN(), nil
		case "Infinity":
			return math.Inf(1), nil
		case "-Infinity":
			return math.Inf(-1), nil
		}
	}
	var f float64
	return f, json.Unmarshal(body, &f)
}

func decodeMap(body json.RawMessage) (any, error) {
	var m struct {
		Fields map[string]json.RawMessage `json:"fields"`
	}
	if err := json.Unmarshal(body, &m); err != nil {
		return nil, err
	}
	out := make(map[string]any, len(m.Fields))
	for key, raw := range m.Fields {
		v, err := decodeValue(raw)
		if err != nil {
			return nil, err
		}
		out[key] = v
	}
	return out, nil
}

func decodeArray(body json.RawMessage) (any, error) {
	var a struct {
		Values []json.RawMessage `json:"values"`
	}
	if err := json.Unmarshal(body, &a); err != nil {
		return nil, err
	}
	out := make([]any, len(a.Values))
	for i, raw := range a.Values {
		v, err := decodeValue(raw)
		if err != nil {
			return nil, err
		}
		out[i] = v
	}
	return out, nil
}

// BenchmarkEncodeLongTranscript times one row with 2,000 segments (a long recording).
func BenchmarkEncodeLongTranscript(b *testing.B) {
	segs := make([]any, 2000)
	for i := range segs {
		segs[i] = map[string]any{"text": "hello there friend", "is_user": false, "start": float64(i), "end": float64(i) + 0.5, "speaker": "SPEAKER_01"}
	}
	row := readmodel.Served{"id": "c", "created_at": time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC), "started_at": nil,
		"finished_at": nil, "structured": map[string]any{"title": "t"}, "transcript_segments": segs}
	b.ReportAllocs()
	for b.Loop() {
		if _, err := Encode(row, nil); err != nil {
			b.Fatal(err)
		}
	}
}

func TestPackedAudioDetail(t *testing.T) {
	for _, c := range loadOracle(t) {
		if c.Name != "every-nested-field" {
			continue
		}
		rows := decodeRows(t, c)
		f := asMap(asList(rows[0]["audio_files"])[0])
		f["chunk_timestamps"] = []any{10.1249, 12.5}
		f["chunk_spans"] = []any{map[string]any{"start": 10.125, "end": 11.875}, map[string]any{"start": 12.5, "end": 13.75}}
		want, err := run(c, rows)
		if err != nil {
			t.Fatal(err)
		}
		f["chunk_spans"] = "z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA=="
		got, err := run(c, rows)
		if err != nil || !bytes.Equal(want, got) {
			t.Fatalf("packed detail changed: %v", err)
		}
		bad := make(readmodel.Served)
		maps.Copy(bad, rows[0])
		bad["id"] = "bad"
		bad["audio_files"] = []any{map[string]any{"chunk_timestamps": []any{1.0}, "chunk_spans": "z1:bad"}, f}
		for _, encode := range []func([]readmodel.Served, func()) (json.RawMessage, error){EncodeList, EncodeCompactList} {
			damaged := 0
			data, encodeErr := encode([]readmodel.Served{bad, readmodel.Served(rows[0])}, func() { damaged++ })
			if damaged != 1 {
				t.Fatalf("counted %d damaged files, want one", damaged)
			}
			var page []map[string]any
			if encodeErr != nil || json.Unmarshal(data, &page) != nil || len(page) != 2 {
				t.Fatalf("damaged audio broke page: %v", encodeErr)
			}
			if page[0]["audio_status"] != "sound unavailable" || page[0]["conversation_audio"] != nil || len(asList(page[0]["audio_files"])) != 1 || bytes.Contains(data, []byte("z1:")) || !bytes.Contains(data, []byte("10.125")) {
				t.Fatal("incorrect page with damaged recording")
			}
		}
		f["chunk_timestamps"] = []any{10.1249}
		got, err = run(c, rows)
		if err != nil || !bytes.Contains(got, []byte("sound unavailable")) || bytes.Contains(got, []byte("z1:")) {
			t.Fatalf("wrong count should affect only playback: %v", err)
		}
		return
	}
	t.Fatal("missing audio fixture")
}
