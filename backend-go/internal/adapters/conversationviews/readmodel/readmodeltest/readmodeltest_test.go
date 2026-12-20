package readmodeltest

import (
	"encoding/json"
	"path/filepath"
	"testing"
	"time"
)

func TestDecodeValue(t *testing.T) {
	raw := json.RawMessage(`{"mapValue":{"fields":{
		"n":{"integerValue":"7"},"d":{"doubleValue":7},"s":{"stringValue":"x"},"z":{"nullValue":null},
		"b":{"bytesValue":"aGk="},"t":{"timestampValue":"2026-12-08T10:00:00.123456Z"},"u":{"timestampValue":"<server-timestamp>"},
		"a":{"arrayValue":{"values":[{"booleanValue":true}]}},"e":{"arrayValue":{}}}}}`)
	got, err := DecodeValue(raw)
	if err != nil {
		t.Fatal(err)
	}
	m, ok := got.(map[string]any)
	if !ok {
		t.Fatalf("decoded %#v", got)
	}
	b, okB := m["b"].([]byte)
	ts, okT := m["t"].(time.Time)
	a, okA := m["a"].([]any)
	e, okE := m["e"].([]any)
	if !okB || !okT || !okA || !okE {
		t.Fatalf("decoded types %#v", m)
	}
	want := time.Date(2026, 12, 8, 10, 0, 0, 123456000, time.UTC)
	if m["n"] != int64(7) || m["d"] != 7.0 || m["s"] != "x" || m["z"] != nil || string(b) != "hi" ||
		!ts.Equal(want) || len(a) != 1 || a[0] != true || e == nil || len(e) != 0 || m["u"] != ServerTimestamp {
		t.Fatalf("decoded %#v", m)
	}
}

func TestSame(t *testing.T) {
	if Same(int64(1), 1.0) || !Same(map[string]any{"a": []any{nil}}, map[string]any{"a": []any{nil}}) {
		t.Fatal("Same: int64 and float64 must differ; equal maps must match")
	}
}

// Every recorded tap of every component decodes, input and output.
func TestEveryRecordedTapDecodes(t *testing.T) {
	dirs, err := filepath.Glob(filepath.Join("..", "*", "testdata", "goldens"))
	if err != nil || len(dirs) == 0 {
		t.Fatalf("no component goldens (err %v)", err)
	}
	for _, dir := range dirs {
		for _, tap := range Load(t, dir) {
			Input(t, tap)
			Return(t, tap)
			Mutated(t, tap)
		}
	}
}
