package rules

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"testing"
)

// readVectors loads one file written by testdata/gen_vectors.py, which runs the Python
// functions this package ports. No expected value in those files is typed by hand.
func readVectors[T any](t *testing.T, name string) T {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		t.Fatalf("read %s: %v", name, err)
	}
	var out T
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatalf("decode %s: %v", name, err)
	}
	return out
}

// pyFloat parses a Python repr back into the float it names.
func pyFloat(t *testing.T, repr string) float64 {
	t.Helper()
	v, err := strconv.ParseFloat(repr, 64)
	if err != nil {
		t.Fatalf("parse %q: %v", repr, err)
	}
	return v
}

func pinsFrom(t *testing.T, rows [][2]string) []Pin {
	t.Helper()
	pins := make([]Pin, len(rows))
	for i, row := range rows {
		pins[i] = Pin{Lat: pyFloat(t, row[0]), Lng: pyFloat(t, row[1])}
	}
	return pins
}
