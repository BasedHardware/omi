package convwire

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// maskedAt stands in for a row's masked store update time (readmodeltest.ServerTimestamp) on
// the way in; maskedWire is how Pydantic writes it, and maps back to the mask on the way out.
var (
	maskedAt   = time.Date(2026, 12, 8, 12, 34, 56, 123456000, time.UTC)
	maskedWire = "2026-12-08T12:34:56.123456Z"
)

// TestRecordedTaps replays every FastAPI serialize_response call the recorder saw (one per
// served list page or detail row) and requires Go's body to equal Python's after JSON
// canonicalization: key order is forgiven, while types are not (an integer never equals a
// float, as in the recording).
func TestRecordedTaps(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens")
	for _, tap := range taps {
		in := readmodeltest.Input(t, tap)
		content := unmaskTaps(in["response_content"])
		var got json.RawMessage
		var err error
		switch c := content.(type) {
		case []any:
			rows := make([]readmodel.Served, len(c))
			for i, row := range c {
				rows[i] = of[map[string]any](t, row)
			}
			got, err = EncodeList(rows, nil)
		case map[string]any:
			got, err = Encode(c, nil)
		default:
			t.Fatalf("%s: response_content is %T", tap.Case, content)
		}
		if err != nil {
			t.Errorf("%s: %v", tap.Case, err)
			continue
		}
		readmodeltest.Equal(t, tap, wireTree(t, tap, got), readmodeltest.Return(t, tap))
	}
	t.Logf("%d taps replayed", len(taps))
}

func unmaskTaps(v any) any {
	switch x := v.(type) {
	case string:
		if x == readmodeltest.ServerTimestamp {
			return maskedAt
		}
	case map[string]any:
		for k, e := range x {
			x[k] = unmaskTaps(e)
		}
	case []any:
		for i, e := range x {
			x[i] = unmaskTaps(e)
		}
	}
	return v
}

// wireTree decodes Go's JSON into the recording's value types: a number token with a
// fraction or exponent is a float64, any other an int64.
func wireTree(t *testing.T, tap readmodeltest.Tap, raw []byte) any {
	t.Helper()
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		t.Fatalf("%s: Go wrote invalid JSON: %v", tap.Case, err)
	}
	return typed(t, v)
}

func typed(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case json.Number:
		if strings.ContainsAny(string(x), ".eE") {
			f, err := x.Float64()
			if err != nil {
				t.Fatalf("number %s: %v", x, err)
			}
			return f
		}
		i, err := x.Int64()
		if err != nil {
			t.Fatalf("number %s: %v", x, err)
		}
		return i
	case string:
		if x == maskedWire {
			return readmodeltest.ServerTimestamp
		}
	case map[string]any:
		for k, e := range x {
			x[k] = typed(t, e)
		}
	case []any:
		for i, e := range x {
			x[i] = typed(t, e)
		}
	}
	return v
}

// of is v as a T, or the test stops: a recorded value of another type is a corpus change.
func of[T any](tb testing.TB, v any) T {
	tb.Helper()
	x, ok := v.(T)
	if !ok {
		tb.Fatalf("goldens: %T where %T was expected", v, x)
	}
	return x
}
