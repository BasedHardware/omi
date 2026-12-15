// Package readmodeltest replays the recorded-Python boundary taps of the conversations read stack
// (SCA-9191). Each component package under readmodel/ keeps its taps in
// testdata/goldens/<case>.json.gz, written by backend-go/parity/port_goldens/conv_split.py from
// the conversations-read corpus (re-record: backend-go/parity/port_goldens/conv_record.sh). A tap is one
// call of one Python oracle function: its bound arguments, and what it returned, changed in
// place or raised. Values use the Firestore REST Value encoding; DecodeValue turns one into Go.
//
// A component test is:
//
//	for _, tap := range readmodeltest.Load(t, "testdata/goldens", "database.conversations:is_visible_conversation") {
//		in := readmodeltest.Input(t, tap)
//		got := rowvisible.Visible(in["conversation"].(map[string]any), ...)
//		readmodeltest.Equal(t, tap, got, readmodeltest.Return(t, tap))
//	}
package readmodeltest

import (
	"bytes"
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// ServerTimestamp is what DecodeValue returns for a time the recorder masked: the store's own
// update time of a row (its updated_at), which follows the real clock. Mask the same fields in a
// Go result before comparing.
const ServerTimestamp = "<server-timestamp>"

// Tap is readmodel.Tap. The recorded JSON keys are lower case; encoding/json matches them.
type Tap = readmodel.Tap

// Load reads every tap file in dir and returns the taps of the named oracles (all taps when
// none is named), in case then call order. It fails the test when the directory holds none.
func Load(tb testing.TB, dir string, oracles ...string) []Tap {
	tb.Helper()
	paths, err := filepath.Glob(filepath.Join(dir, "*.json"))
	zipped, zerr := filepath.Glob(filepath.Join(dir, "*.json.gz"))
	paths = append(paths, zipped...)
	if err != nil || zerr != nil || len(paths) == 0 {
		tb.Fatalf("goldens: no tap files in %s (err %v)", dir, err)
	}
	sort.Strings(paths)
	want := map[string]bool{}
	for _, oracle := range oracles {
		want[oracle] = true
	}
	var out []Tap
	for _, path := range paths {
		raw, err := readFile(path)
		if err != nil {
			tb.Fatalf("goldens: %v", err)
		}
		var taps []Tap
		if err := json.Unmarshal(raw, &taps); err != nil {
			tb.Fatalf("goldens: %s: %v", path, err)
		}
		for _, tap := range taps {
			if len(want) == 0 || want[tap.Oracle] {
				out = append(out, tap)
			}
		}
	}
	if len(out) == 0 {
		tb.Fatalf("goldens: no taps of %v in %s", oracles, dir)
	}
	return out
}

func readFile(path string) ([]byte, error) {
	raw, err := os.ReadFile(path) //nolint:gosec // a test reads its own testdata
	if err != nil || !strings.HasSuffix(path, ".gz") {
		return raw, err
	}
	zr, err := gzip.NewReader(bytes.NewReader(raw))
	if err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	data, err := io.ReadAll(zr)
	if closeErr := zr.Close(); err == nil {
		err = closeErr
	}
	return data, err
}

// Input is the tap's bound arguments by parameter name.
func Input(tb testing.TB, tap Tap) map[string]any {
	tb.Helper()
	return mapOf(tb, tap, tap.Input)
}

// Return is what the oracle returned (nil for a tap that raised).
func Return(tb testing.TB, tap Tap) any {
	tb.Helper()
	if tap.Error != "" {
		return nil
	}
	return mapOf(tb, tap, tap.Output)["return"]
}

// Mutated is each argument the oracle changed in place, after the call (empty when none).
func Mutated(tb testing.TB, tap Tap) map[string]any {
	tb.Helper()
	if tap.Error != "" {
		return map[string]any{}
	}
	mutated, ok := mapOf(tb, tap, tap.Output)["mutated"].(map[string]any)
	if !ok {
		return map[string]any{}
	}
	return mutated
}

// Equal fails the test, naming the case and oracle, when got is not want. Both are decoded
// values (DecodeValue's types); an int64 never equals a float64, as in the wire.
func Equal(tb testing.TB, tap Tap, got, want any) {
	tb.Helper()
	if !Same(got, want) {
		tb.Errorf("%s %s:\n got  %#v\n want %#v", tap.Case, tap.Oracle, got, want)
	}
}

// Same reports whether two decoded values are equal: same type and value, maps by key, arrays in
// order, times by instant, NaN equal to NaN.
func Same(a, b any) bool {
	switch x := a.(type) {
	case nil:
		return b == nil
	case map[string]any:
		return sameMap(x, b)
	case []any:
		return sameArray(x, b)
	case []byte:
		y, ok := b.([]byte)
		return ok && bytes.Equal(x, y)
	case time.Time:
		y, ok := b.(time.Time)
		return ok && x.Equal(y)
	case float64:
		y, ok := b.(float64)
		return ok && (x == y || (math.IsNaN(x) && math.IsNaN(y)))
	}
	return a == b
}

func sameMap(x map[string]any, b any) bool {
	y, ok := b.(map[string]any)
	if !ok || len(x) != len(y) {
		return false
	}
	for key, value := range x {
		other, found := y[key]
		if !found || !Same(value, other) {
			return false
		}
	}
	return true
}

func sameArray(x []any, b any) bool {
	y, ok := b.([]any)
	if !ok || len(x) != len(y) {
		return false
	}
	for i := range x {
		if !Same(x[i], y[i]) {
			return false
		}
	}
	return true
}

func mapOf(tb testing.TB, tap Tap, raw json.RawMessage) map[string]any {
	tb.Helper()
	decoded, err := DecodeValue(raw)
	if err != nil {
		tb.Fatalf("goldens: %s %s: %v", tap.Case, tap.Oracle, err)
	}
	m, ok := decoded.(map[string]any)
	if !ok {
		tb.Fatalf("goldens: %s %s: not a mapValue", tap.Case, tap.Oracle)
	}
	return m
}

// DecodeValue turns one Firestore REST Value into Go: nil, bool, int64, float64, string,
// []byte, time.Time (UTC), map[string]any, []any. A referenceValue is its path string; a masked
// timestamp is ServerTimestamp.
func DecodeValue(raw json.RawMessage) (any, error) {
	var v map[string]json.RawMessage
	if err := json.Unmarshal(raw, &v); err != nil {
		return nil, fmt.Errorf("value: %w", err)
	}
	if len(v) != 1 {
		return nil, fmt.Errorf("value: want one kind, got %d", len(v))
	}
	for kind, body := range v {
		return decodeKind(kind, body)
	}
	return nil, errors.New("value: empty")
}

func decodeKind(kind string, body json.RawMessage) (any, error) {
	switch kind {
	case "nullValue":
		return nil, nil //nolint:nilnil // a null Value is Go nil, and decoding it did not fail
	case "booleanValue":
		var b bool
		err := json.Unmarshal(body, &b)
		return b, err
	case "integerValue":
		var s string
		if err := json.Unmarshal(body, &s); err != nil {
			return nil, err
		}
		return strconv.ParseInt(s, 10, 64)
	case "doubleValue":
		return decodeDouble(body)
	case "stringValue", "referenceValue":
		var s string
		err := json.Unmarshal(body, &s)
		return s, err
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
		if s == ServerTimestamp {
			return ServerTimestamp, nil
		}
		ts, err := time.Parse(time.RFC3339Nano, s)
		return ts.UTC(), err
	case "mapValue":
		return decodeMap(body)
	case "arrayValue":
		return decodeArray(body)
	}
	return nil, fmt.Errorf("value: unknown kind %q", kind)
}

func decodeDouble(body json.RawMessage) (any, error) {
	var f float64
	if err := json.Unmarshal(body, &f); err == nil {
		return f, nil
	}
	var s string
	if err := json.Unmarshal(body, &s); err != nil {
		return nil, err
	}
	switch s {
	case "nan":
		return math.NaN(), nil
	case "inf":
		return math.Inf(1), nil
	case "-inf":
		return math.Inf(-1), nil
	}
	return nil, fmt.Errorf("value: double %q", s)
}

func decodeMap(body json.RawMessage) (any, error) {
	var m struct {
		Fields map[string]json.RawMessage `json:"fields"`
	}
	if err := json.Unmarshal(body, &m); err != nil {
		return nil, err
	}
	out := make(map[string]any, len(m.Fields))
	for name, field := range m.Fields {
		decoded, err := DecodeValue(field)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", name, err)
		}
		out[name] = decoded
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
	out := make([]any, 0, len(a.Values))
	for i, item := range a.Values {
		decoded, err := DecodeValue(item)
		if err != nil {
			return nil, fmt.Errorf("[%d]: %w", i, err)
		}
		out = append(out, decoded)
	}
	return out, nil
}
