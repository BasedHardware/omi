package homeproject

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// oracleCase is one call recorded from the Python oracle by testdata/oracle.py.
type oracleCase struct {
	Case      string            `json:"case"`
	Kind      string            `json:"kind"`
	ShowHeld  bool              `json:"show_held"`
	Admission *string           `json:"admission"`
	Env       map[string]string `json:"env"`
	Row       json.RawMessage   `json:"row"`
	Out       json.RawMessage   `json:"out"`
}

type oracleFile struct {
	Now   string       `json:"now"`
	Cases []oracleCase `json:"cases"`
}

// minRaiseCases is how many recorded calls Python raises on: each raising input, list and detail.
const minRaiseCases = 18 // The other 17 exercised retired wait clocks and admission reads.

// minListTaps is the lane's done-check floor for homeproject list rows.
const minListTaps = 35

func loadOracle(t *testing.T) (time.Time, []oracleCase) {
	t.Helper()
	raw, err := os.ReadFile("testdata/oracle.json")
	if err != nil {
		t.Fatalf("read oracle: %v", err)
	}
	var file oracleFile
	if err = json.Unmarshal(raw, &file); err != nil {
		t.Fatalf("parse oracle: %v", err)
	}
	now, err := time.Parse(time.RFC3339Nano, file.Now)
	if err != nil {
		t.Fatalf("oracle now: %v", err)
	}
	return now, file.Cases
}

// decode reads a recorded value: {"$dt": iso} is a datetime, a JSON number with a point or
// an exponent is a Python float, any other number a Python int.
func decode(t *testing.T, raw json.RawMessage) map[string]any {
	t.Helper()
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		t.Fatalf("decode: %v", err)
	}
	m, ok := typed(t, v).(map[string]any)
	if !ok {
		t.Fatalf("recorded value is not an object")
	}
	return m
}

func typed(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case map[string]any:
		if s, ok := x["$dt"].(string); ok && len(x) == 1 {
			at, err := time.Parse(time.RFC3339Nano, s)
			if err != nil {
				t.Fatalf("datetime %q: %v", s, err)
			}
			return at
		}
		out := make(map[string]any, len(x))
		for k, e := range x {
			out[k] = typed(t, e)
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = typed(t, e)
		}
		return out
	case json.Number:
		if strings.ContainsAny(x.String(), ".eE") {
			f, err := x.Float64()
			if err != nil {
				t.Fatalf("float %s: %v", x, err)
			}
			return f
		}
		n, err := x.Int64()
		if err != nil {
			t.Fatalf("int %s: %v", x, err)
		}
		return n
	}
	return v
}

// diff reports the first place two values differ, type-strict: a Python int is not a float.
func diff(path string, want, got any) string {
	switch w := want.(type) {
	case map[string]any:
		g, ok := asMap(got)
		if !ok {
			return fmt.Sprintf("%s: want object, got %T", path, got)
		}
		for _, k := range slices.Compact(slices.Sorted(slices.Values(append(keysOf(w), keysOf(g)...)))) {
			wv, wok := w[k]
			gv, gok := g[k]
			if wok != gok {
				return fmt.Sprintf("%s.%s: python has key %v, go has key %v", path, k, wok, gok)
			}
			if d := diff(path+"."+k, wv, gv); d != "" {
				return d
			}
		}
		return ""
	case []any:
		g, ok := got.([]any)
		if !ok || len(g) != len(w) {
			return fmt.Sprintf("%s: want %d-item list, got %#v", path, len(w), got)
		}
		for i := range w {
			if d := diff(fmt.Sprintf("%s[%d]", path, i), w[i], g[i]); d != "" {
				return d
			}
		}
		return ""
	case time.Time:
		if g, ok := got.(time.Time); !ok || !g.Equal(w) {
			return fmt.Sprintf("%s: want %v, got %#v", path, w, got)
		}
		return ""
	case float64:
		if g, ok := got.(float64); !ok || (g != w && !(math.IsNaN(g) && math.IsNaN(w))) {
			return fmt.Sprintf("%s: want float %v, got %#v", path, w, got)
		}
		return ""
	}
	if want != got {
		return fmt.Sprintf("%s: want %#v, got %#v", path, want, got)
	}
	return ""
}

// run calls the projection on a case's row; the caller's row is returned for the purity check.
func run(t *testing.T, now time.Time, c oracleCase) (out map[string]any, row readmodel.Row, err error) {
	t.Helper()
	row = readmodel.Row(decode(t, c.Row))
	var adm *readmodel.Admission
	if c.Admission != nil {
		a := readmodel.Admission(*c.Admission)
		adm = &a
	}
	cfg := readmodel.HomeConfig(c.Env)
	if c.Kind == "detail" {
		out, err = DetailHold(row, adm, now, cfg)
	} else {
		out, err = ListRow(row, readmodel.ListRowInputs{ShowHeld: c.ShowHeld, Admission: adm, Now: now, Config: cfg})
	}
	return out, row, err
}

// checkRaise holds the raise rule: Go refuses with a *RaiseError exactly where Python raised.
// It reports whether the case is a raise.
func checkRaise(t *testing.T, want map[string]any, out map[string]any, err error) bool {
	t.Helper()
	pyErr, raised := want["$raises"]
	var raise *RaiseError
	switch {
	case raised && !errors.As(err, &raise):
		t.Fatalf("python raises %v; go returned err %v and served %v", pyErr, err, out != nil)
	case raised && out != nil:
		t.Fatalf("python raises %v; go served a row with %v", pyErr, err)
	case !raised && err != nil:
		t.Fatalf("python serves the row; go refused: %v", err)
	}
	return raised
}

// TestMatchesPythonOracle replays every recorded oracle call and compares the whole served dict.
func TestMatchesPythonOracle(t *testing.T) {
	now, cases := loadOracle(t)
	list := 0
	for _, c := range cases {
		if c.Kind == "list" {
			list++
		}
		t.Run(c.Case, func(t *testing.T) {
			want := decode(t, c.Out)
			got, _, err := run(t, now, c)
			if checkRaise(t, want, got, err) {
				return
			}
			if d := diff("row", want, got); d != "" {
				t.Fatal(d)
			}
		})
	}
	raises := 0
	for _, c := range cases {
		if strings.Contains(string(c.Out), `"$raises"`) {
			raises++
		}
	}
	if raises < minRaiseCases {
		t.Fatalf("%d raising cases, want at least %d", raises, minRaiseCases)
	}
	if list < minListTaps {
		t.Fatalf("%d list cases, want at least %d", list, minListTaps)
	}
}

// TestListRowSurvivingKeysMatchPython walks every key of a fully populated row, locked and
// unlocked, through ListRow for each ShowHeld value: a key survives in Go exactly when it
// survives in Python, at the top level and inside structured, speaker_resolution and each
// transcript segment. A field Python removes must never survive in Go.
func TestListRowSurvivingKeysMatchPython(t *testing.T) {
	now, cases := loadOracle(t)
	walked := 0
	for _, c := range cases {
		if c.Kind != "list" || (!strings.HasPrefix(c.Case, "locked-full/") && !strings.HasPrefix(c.Case, "unlocked-full/")) {
			continue
		}
		walked++
		t.Run(c.Case, func(t *testing.T) {
			in, want := decode(t, c.Row), decode(t, c.Out)
			got, _, err := run(t, now, c)
			if checkRaise(t, want, got, err) {
				t.Fatal("the full rows must serve")
			}
			walkKeys(t, "row", in, want, got)
		})
	}
	if walked != 4 {
		t.Fatalf("walked %d full rows, want locked and unlocked for each ShowHeld value", walked)
	}
}

func walkKeys(t *testing.T, path string, in, want, got map[string]any) {
	t.Helper()
	if !slices.Equal(keysOf(want), keysOf(got)) {
		t.Errorf("%s: python keys %v, go keys %v", path, keysOf(want), keysOf(got))
	}
	for key, value := range in {
		_, kept := want[key]
		_, survived := got[key]
		if kept != survived {
			t.Errorf("%s.%s: python keeps it %v, go keeps it %v", path, key, kept, survived)
		}
		if nested, ok := value.(map[string]any); ok && kept && survived {
			w, _ := asMap(want[key])
			g, _ := asMap(got[key])
			walkKeys(t, path+"."+key, nested, w, g)
		}
		segments, ok := value.([]any)
		if !ok || key != "transcript_segments" {
			continue
		}
		ws, gs := asList(want[key]), asList(got[key])
		for i, s := range segments {
			seg, _ := asMap(s)
			if i < len(ws) && i < len(gs) {
				w, _ := asMap(ws[i])
				g, _ := asMap(gs[i])
				walkKeys(t, fmt.Sprintf("%s.%s[%d]", path, key, i), seg, w, g)
			}
		}
	}
}

func keysOf(m map[string]any) []string { return slices.Sorted(maps.Keys(m)) }

// TestInputRowUnchanged: Python projects onto copies; the caller's row must not change.
func TestInputRowUnchanged(t *testing.T) {
	now, cases := loadOracle(t)
	for _, c := range cases {
		t.Run(c.Case, func(t *testing.T) {
			got, row, err := run(t, now, c)
			checkRaise(t, decode(t, c.Out), got, err)
			if d := diff("row", decode(t, c.Row), map[string]any(row)); d != "" {
				t.Fatal(d)
			}
		})
	}
}

// TestSplitSentencesMatchesPythonSplit pins re.split's empty-match rules on the cases where
// a zero-width split follows another split.
func TestSplitSentencesMatchesPythonSplit(t *testing.T) {
	for _, tc := range []struct {
		in      string
		newline bool
		want    []string
	}{
		{"。。", true, []string{"。", "。", ""}},
		{"。\nA", true, []string{"。", "A"}},
		{"Done. Next", true, []string{"Done.", "Next"}},
		{"Done. \nNext", false, []string{"Done.", "Next"}},
		{"done. next", true, []string{"done. next"}},
		{"a\nb", false, []string{"a\nb"}},
	} {
		if got := splitSentences(tc.in, tc.newline); !slices.Equal(got, tc.want) {
			t.Errorf("splitSentences(%q, %v) = %q, want %q", tc.in, tc.newline, got, tc.want)
		}
	}
}
