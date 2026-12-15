package rowvisible

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// oracleCase is one synthetic row scored by the real Python oracle (testdata/gen_cases.py).
type oracleCase struct {
	Case             string          `json:"case"`
	Fn               string          `json:"fn"`     // visible | detail | scout
	Origin           string          `json:"origin"` // reason-x-option | boundary
	Fields           json.RawMessage `json:"fields"`
	Options          map[string]bool `json:"options"`
	IncludeDiscarded *bool           `json:"include_discarded"`
	Want             json.RawMessage `json:"want"` // true, false, or "raises" (Python raises: a 500)
}

// Minimum reason × option counts: 16 rows (15 hidden reasons and a control) × 8 option sets,
// the same 15 non-empty rows × 3 detail include_discarded values, and 6 scout rows × 4.
const (
	wantVisibleReasonCases = 16 * 8
	wantDetailReasonCases  = 15 * 3
	wantScoutCases         = 6 * 4
)

func TestOracleCases(t *testing.T) {
	now, cases := loadCases(t)
	counts := map[string]int{}
	for _, c := range cases {
		fields := decodeFields(t, c.Fields)
		var got bool
		var err error
		switch c.Fn {
		case "visible":
			got, err = Visible(fields, readmodel.Visibility{
				IncludeDiscarded:  c.Options["include_discarded"],
				Presentation:      c.Options["presentation"],
				IncludeRecordings: c.Options["include_recordings"],
				HideHome:          c.Options["hide_home"],
				CaptureOnly:       c.Options["capture_only"],
				ShowHeld:          c.Options["show_held"],
				Now:               now,
			})
		case "detail":
			got, err = DetailVisible(readmodel.Row(fields), c.IncludeDiscarded, now)
		case "scout":
			got = ScoutHidden(fields, c.Options["include_recordings"], c.Options["hide_home"])
		default:
			t.Fatalf("%s: unknown fn %q", c.Case, c.Fn)
		}
		want := string(c.Want)
		switch {
		case want == `"raises"`:
			if !errors.Is(err, ErrPythonRaises) {
				t.Errorf("%s: got (%v, %v), Python raises", c.Case, got, err)
			}
			counts["raises"]++
		case err != nil:
			t.Errorf("%s: unexpected error %v, Python %s", c.Case, err, want)
		case (want == "true") != got:
			t.Errorf("%s: got %v, Python %s", c.Case, got, want)
		}
		counts[c.Fn+"/"+c.Origin]++
	}
	for key, want := range map[string]int{
		"visible/reason-x-option": wantVisibleReasonCases,
		"detail/reason-x-option":  wantDetailReasonCases,
		"scout/reason-x-option":   wantScoutCases,
	} {
		if counts[key] != want {
			t.Errorf("%s: %d cases, want %d", key, counts[key], want)
		}
	}
	t.Logf("cases by kind: %v (total %d)", counts, len(cases))
}

// TestScoutNeverHidesAVisibleRow is _Scout's contract: it may only say hidden for a row the full
// predicate also hides.
func TestScoutNeverHidesAVisibleRow(t *testing.T) {
	now, cases := loadCases(t)
	for _, c := range cases {
		if c.Fn != "visible" || string(c.Want) != "true" {
			continue
		}
		fields := decodeFields(t, c.Fields)
		if ScoutHidden(fields, c.Options["include_recordings"], c.Options["hide_home"]) {
			t.Errorf("%s: scout hides a row Python shows (now %s)", c.Case, now)
		}
	}
}

func loadCases(t *testing.T) (time.Time, []oracleCase) {
	t.Helper()
	raw, err := os.ReadFile("testdata/cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Now   json.RawMessage `json:"now"`
		Cases []oracleCase    `json:"cases"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	now, ok := decodeValue(t, doc.Now).(time.Time)
	if !ok {
		t.Fatal("now is not a time")
	}
	return now, doc.Cases
}

func decodeFields(t *testing.T, raw json.RawMessage) map[string]any {
	t.Helper()
	fields, ok := decodeValue(t, raw).(map[string]any)
	if !ok {
		return nil // JSON null: the empty-row case
	}
	return fields
}

// decodeValue turns the generator's JSON into docstore's value types: int64, float64 ($f),
// time.Time ($t), []byte ($b), string, bool, nil, []any, map[string]any.
func decodeValue(t *testing.T, raw json.RawMessage) any {
	t.Helper()
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		t.Fatal(err)
	}
	return convert(t, v)
}

func convert(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case json.Number:
		n, err := x.Int64()
		if err != nil {
			t.Fatalf("bare non-integer %s", x)
		}
		return n
	case []any:
		for i := range x {
			x[i] = convert(t, x[i])
		}
		return x
	case map[string]any:
		if len(x) == 1 {
			if s, ok := x["$t"].(string); ok {
				at, err := time.Parse(time.RFC3339Nano, s)
				if err != nil {
					t.Fatal(err)
				}
				return at
			}
			if s, ok := x["$b"].(string); ok {
				b, err := base64.StdEncoding.DecodeString(s)
				if err != nil {
					t.Fatal(err)
				}
				return b
			}
			if n, ok := x["$f"].(json.Number); ok {
				f, err := n.Float64()
				if err != nil {
					t.Fatal(err)
				}
				return f
			}
		}
		for k := range x {
			x[k] = convert(t, x[k])
		}
		return x
	}
	return v
}
