package rowprep

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"slices"
	"strconv"
	"testing"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// testSecret is the backend test suite's own encryption secret (backend/tests/conftest.py),
// the one testdata/oracle.py sealed its synthetic rows with.
const testSecret = "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv"

// oracleCase is one record of testdata/cases.json: a synthetic row and Python's answer for it.
// Each is named after the rowprep tap it becomes when the recorder's taps land.
type oracleCase struct {
	Case       string          `json:"case"`
	Owner      string          `json:"owner"`
	Fields     json.RawMessage `json:"fields"`
	Transcript struct {
		Form     string          `json:"form"`
		Outcome  string          `json:"outcome"`
		Segments json.RawMessage `json:"segments"`
	} `json:"transcript"`
	TimeZone    oracleFact `json:"time_zone"`
	Suggestable oracleFact `json:"suggestable"`
	Overlay     oracleFact `json:"overlay"`
	Now         string     `json:"now"`
	Want        struct {
		Row   json.RawMessage `json:"row"`
		Error string          `json:"error"`
	} `json:"want"`
	Calls map[string]int `json:"calls"`
}

type oracleFact struct {
	Value json.RawMessage `json:"value"`
	Error string          `json:"error"`
}

type budgetError struct{}

func (budgetError) Error() string         { return "list read budget exhausted" }
func (budgetError) BudgetExhausted() bool { return true }

func (f oracleFact) answer(t *testing.T) (any, error) {
	t.Helper()
	switch f.Error {
	case "":
		return decodeValue(t, f.Value), nil
	case "budget":
		return nil, budgetError{}
	default:
		return nil, errors.New("owner read failed")
	}
}

func TestPrepareMatchesPython(t *testing.T) {
	raw, err := os.ReadFile("testdata/cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []oracleCase
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	codec := crypt.New(testSecret)
	for _, tc := range cases {
		t.Run(tc.Case, func(t *testing.T) { runCase(t, codec, tc) })
	}
	t.Logf("%d Python-recorded cases", len(cases))
}

func runCase(t *testing.T, codec crypt.Codec, tc oracleCase) {
	t.Helper()
	stored, transcript, now := caseInput(t, tc)
	calls := map[string]int{}
	facts := caseFacts(t, tc, calls)
	row, present, err := Prepare(stored, transcript, tc.Owner, codec, pythonReveal(codec, tc.Owner), facts, now)
	switch {
	case tc.Want.Error == "budget":
		if !isBudget(err) {
			t.Fatalf("Python ran out of read budget; Go answered %v, %v", present, err)
		}
	case tc.Want.Error != "":
		if err == nil {
			t.Fatalf("Python raised %s; Go answered a row", tc.Want.Error)
		}
	case err != nil:
		t.Fatalf("Python answered a row; Go failed: %v", err)
	default:
		want := decodeValue(t, tc.Want.Row)
		if want == nil {
			if present {
				t.Fatalf("Python read the row as None; Go served it")
			}
			return
		}
		if !present {
			t.Fatalf("Python served the row; Go read it as None")
		}
		if diff := difference("row", want, map[string]any(row)); diff != "" {
			t.Fatal(diff)
		}
	}
	for _, kind := range []string{"time_zone", "suggestable", "overlay"} {
		if calls[kind] != tc.Calls[kind] {
			t.Errorf("%s read %d times; Python read it %d times", kind, calls[kind], tc.Calls[kind])
		}
	}
}

func caseInput(t *testing.T, tc oracleCase) (readmodel.Stored, readmodel.Transcript, time.Time) {
	t.Helper()
	fields, _ := decodeValue(t, tc.Fields).(map[string]any)
	id, _ := fields["id"].(string)
	transcript := readmodel.Transcript{
		Form:    readmodel.TranscriptForm(tc.Transcript.Form),
		Outcome: readmodel.TranscriptOutcome(tc.Transcript.Outcome),
	}
	if len(tc.Transcript.Segments) > 0 && string(tc.Transcript.Segments) != "null" {
		transcript.Segments, _ = decodeValue(t, tc.Transcript.Segments).([]any)
	}
	now, err := time.Parse(time.RFC3339Nano, tc.Now)
	if err != nil {
		t.Fatal(err)
	}
	return readmodel.Stored{ID: id, Fields: fields}, transcript, now
}

func caseFacts(t *testing.T, tc oracleCase, calls map[string]int) readmodel.OwnerFacts {
	t.Helper()
	return readmodel.OwnerFacts{
		TimeZone: func() (*string, error) {
			calls["time_zone"]++
			v, err := tc.TimeZone.answer(t)
			if err != nil || v == nil {
				return nil, err
			}
			s, _ := v.(string)
			return &s, nil
		},
		SuggestableVoices: func() (map[string]bool, error) {
			calls["suggestable"]++
			v, err := tc.Suggestable.answer(t)
			if err != nil {
				return nil, err
			}
			allowed := map[string]bool{}
			list, _ := v.([]any)
			for _, id := range list {
				s, _ := id.(string)
				allowed[s] = true
			}
			return allowed, nil
		},
		Overlay: func(string, any) ([]any, error) {
			calls["overlay"]++
			v, err := tc.Overlay.answer(t)
			if err != nil {
				return nil, err
			}
			rows, _ := v.([]any)
			return rows, nil
		},
	}
}

// pythonReveal stands in for storedcodec's RevealJSON with Python's _reveal_json_value: a
// failed decrypt hands the ciphertext on, as encryption.decrypt does.
func pythonReveal(c crypt.Codec, owner string) func(any, bool) (any, error) {
	return func(raw any, compressed bool) (any, error) {
		switch x := raw.(type) {
		case map[string]any, []any:
			return raw, nil
		case string:
			payload := x
			if plain, err := c.Open(owner, x); x != "" && err == nil && utf8.Valid(plain) {
				payload = string(plain)
			}
			if !compressed {
				return decodeJSON([]byte(payload))
			}
			blob, err := hex.DecodeString(payload)
			if err != nil {
				return nil, err
			}
			return inflateJSON(blob)
		case []byte:
			if compressed {
				return inflateJSON(x)
			}
		}
		return nil, fmt.Errorf("undecodable json blob %T", raw)
	}
}

func inflateJSON(blob []byte) (any, error) {
	r, err := zlib.NewReader(bytes.NewReader(blob))
	if err != nil {
		return nil, err
	}
	plain, err := io.ReadAll(r)
	if err != nil {
		return nil, err
	}
	return decodeJSON(plain)
}

// decodeValue reads the Firestore REST Value encoding the oracle (and the parity taps) write.
func decodeValue(t *testing.T, raw json.RawMessage) any {
	t.Helper()
	if len(raw) == 0 || string(raw) == "null" {
		return nil
	}
	var tagged map[string]json.RawMessage
	must(t, json.Unmarshal(raw, &tagged))
	for kind, body := range tagged {
		return decodeTagged(t, kind, body)
	}
	t.Fatalf("empty value %s", raw)
	return nil
}

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func decodeTagged(t *testing.T, kind string, body json.RawMessage) any {
	t.Helper()
	var s string
	switch kind {
	case "nullValue":
		return nil
	case "booleanValue":
		var b bool
		must(t, json.Unmarshal(body, &b))
		return b
	case "doubleValue":
		return decodeDouble(t, body)
	case "arrayValue":
		var a struct {
			Values []json.RawMessage `json:"values"`
		}
		must(t, json.Unmarshal(body, &a))
		out := make([]any, len(a.Values))
		for i, item := range a.Values {
			out[i] = decodeValue(t, item)
		}
		return out
	case "mapValue":
		var m struct {
			Fields map[string]json.RawMessage `json:"fields"`
		}
		must(t, json.Unmarshal(body, &m))
		out := make(map[string]any, len(m.Fields))
		for k, item := range m.Fields {
			out[k] = decodeValue(t, item)
		}
		return out
	}
	must(t, json.Unmarshal(body, &s))
	switch kind {
	case "integerValue":
		n, err := strconv.ParseInt(s, 10, 64)
		must(t, err)
		return n
	case "timestampValue":
		ts, err := time.Parse(time.RFC3339Nano, s)
		must(t, err)
		return ts
	case "stringValue":
		return s
	case "bytesValue":
		b, err := base64.StdEncoding.DecodeString(s)
		must(t, err)
		return b
	}
	t.Fatalf("unknown value kind %q", kind)
	return nil
}

func decodeDouble(t *testing.T, body json.RawMessage) float64 {
	t.Helper()
	var s string
	if json.Unmarshal(body, &s) == nil {
		switch s {
		case "NaN":
			return math.NaN()
		case "Infinity":
			return math.Inf(1)
		case "-Infinity":
			return math.Inf(-1)
		}
	}
	var f float64
	must(t, json.Unmarshal(body, &f))
	return f
}

// difference reports the first place got differs from want, with types compared strictly
// (an integer is not a float) and times compared to the nanosecond.
func difference(path string, want, got any) string {
	switch w := want.(type) {
	case map[string]any:
		g, ok := got.(map[string]any)
		if !ok {
			return fmt.Sprintf("%s: want a map, got %T %v", path, got, got)
		}
		keys := slices.Sorted(func(yield func(string) bool) {
			for k := range w {
				if !yield(k) {
					return
				}
			}
			for k := range g {
				if _, seen := w[k]; !seen && !yield(k) {
					return
				}
			}
		})
		for _, k := range keys {
			wv, wok := w[k]
			gv, gok := g[k]
			if wok != gok {
				return fmt.Sprintf("%s.%s: Python has it %v (%v), Go has it %v (%v)", path, k, wok, wv, gok, gv)
			}
			if d := difference(path+"."+k, wv, gv); d != "" {
				return d
			}
		}
		return ""
	case []any:
		g, ok := got.([]any)
		if !ok || len(g) != len(w) {
			return fmt.Sprintf("%s: want %d items %v, got %T %v", path, len(w), w, got, got)
		}
		for i := range w {
			if d := difference(fmt.Sprintf("%s[%d]", path, i), w[i], g[i]); d != "" {
				return d
			}
		}
		return ""
	case time.Time:
		if g, ok := got.(time.Time); !ok || !g.Equal(w) {
			return fmt.Sprintf("%s: want %v, got %T %v", path, w, got, got)
		}
		return ""
	case []byte:
		if g, ok := got.([]byte); !ok || !bytes.Equal(g, w) {
			return fmt.Sprintf("%s: want bytes %q, got %T %v", path, w, got, got)
		}
		return ""
	case float64:
		if g, ok := got.(float64); !ok || (g != w && !(math.IsNaN(g) && math.IsNaN(w))) {
			return fmt.Sprintf("%s: want float %v, got %T %v", path, w, got, got)
		}
		return ""
	}
	if fmt.Sprintf("%T %v", want, want) != fmt.Sprintf("%T %v", got, got) {
		return fmt.Sprintf("%s: want %T %v, got %T %v", path, want, want, got, got)
	}
	return ""
}
