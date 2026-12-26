package pyvalue

import (
	"bytes"
	"encoding/json"
	"math"
	"os"
	"strconv"
	"testing"
)

func TestPythonValues(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/values.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases struct {
		Bool    [][2]json.RawMessage `json:"bool"`
		Float   []json.RawMessage    `json:"float"`
		String  []json.RawMessage    `json:"string"`
		Compact string               `json:"compact"`
	}
	if err = json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	for _, pair := range cases.Bool {
		var value any
		if i, e := strconv.ParseInt(string(pair[0]), 10, 64); e == nil {
			value = i
		} else if err = json.Unmarshal(pair[0], &value); err != nil {
			t.Fatal(err)
		}
		got, valid := ParseBool(value)
		if valid != (string(pair[1]) != "null") || got != (string(pair[1]) == "true") {
			t.Errorf("ParseBool(%s) = %v, %v, want %s", pair[0], got, valid, pair[1])
		}
	}

	for _, raw := range cases.Float {
		var v float64
		if err = json.Unmarshal(raw, &v); err != nil {
			t.Fatal(err)
		}
		if got := Float(v); got != string(raw) {
			t.Errorf("Float(%v) = %q, want %s", v, got, raw)
		}
	}
	var strings []string
	for _, raw := range cases.String {
		var v string
		if err = json.Unmarshal(raw, &v); err != nil {
			t.Fatal(err)
		}
		strings = append(strings, v)
		var b bytes.Buffer
		b.WriteByte('[')
		WriteString(&b, v)
		if !bytes.Equal(b.Bytes()[1:], raw) {
			t.Errorf("WriteString(%q) = %s, want %s", v, b.Bytes()[1:], raw)
		}
	}
	got, err := CompactJSON(map[string]any{"x": strings})
	if err != nil || string(got) != cases.Compact {
		t.Errorf("CompactJSON = %s (%v), want %s", got, err, cases.Compact)
	}
}

func TestNonFiniteJSON(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		value float64
		want  string
	}{{math.Inf(1), "Infinity"}, {math.Inf(-1), "-Infinity"}, {math.NaN(), "NaN"}} {
		if got := Float(tc.value); got != tc.want {
			t.Errorf("Float(%v) = %s, want %s", tc.value, got, tc.want)
		}
		if _, err := CompactJSON(tc.value); err == nil {
			t.Errorf("accepted unnormalized float %v", tc.value)
		}
	}
}
