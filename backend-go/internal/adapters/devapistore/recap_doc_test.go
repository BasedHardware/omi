package devapistore

import (
	"bytes"
	"encoding/json"
	"math"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
)

// recapInternal are the stored fields Python returns and Go leaves out (README "Recap fields").
var recapInternal = []string{"notification_delivery_completed", "carry_conversation_ids", "hidden", "internal_score"}

// firestoreValue decodes a vector input as the Firestore client does: integers are int64,
// other numbers float64, {"$time"} a timestamp and {"$float"} a non-finite float.
func firestoreValue(t *testing.T, v any) any {
	t.Helper()
	switch v := v.(type) {
	case json.Number:
		if n, err := v.Int64(); err == nil && !strings.ContainsAny(v.String(), ".eE") {
			return n
		}
		f, err := v.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return f
	case map[string]any:
		if raw, ok := v["$time"].(string); ok && len(v) == 1 {
			stamp, err := time.Parse(time.RFC3339Nano, raw)
			if err != nil {
				t.Fatal(err)
			}
			return stamp.UTC()
		}
		if raw, ok := v["$float"].(string); ok && len(v) == 1 {
			f, _ := strconv.ParseFloat(raw, 64)
			return f
		}
		out := map[string]any{}
		for k, item := range v {
			out[k] = firestoreValue(t, item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = firestoreValue(t, item)
		}
		return out
	}
	return v
}

func canonicalJSON(t *testing.T, v any) string {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	var round any
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	if err := d.Decode(&round); err != nil {
		t.Fatal(err)
	}
	data, err = json.Marshal(round)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

// summary returns, for every recorded document, what Python serves (testdata/recap_record.py)
// minus the internal fields, and refuses what Python refuses: old and new document shapes,
// Pydantic's lax types, defaults, null-filling and nested type errors.
func TestRecapMatchesPythonModel(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/recap_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name string         `json:"name"`
		Doc  any            `json:"doc"`
		Full map[string]any `json:"full"`
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	if err := d.Decode(&cases); err != nil {
		t.Fatal(err)
	}
	for _, tc := range cases {
		doc, _ := firestoreValue(t, tc.Doc).(map[string]any)
		got, ok := summary(doc)
		if ok != (tc.Full != nil) {
			t.Errorf("%s: served %v, Python served %v", tc.Name, ok, tc.Full != nil)
			continue
		}
		if !ok {
			continue
		}
		for key := range tc.Full {
			if slices.Contains(recapInternal, key) {
				delete(tc.Full, key)
			}
		}
		if g, w := canonicalJSON(t, got), canonicalJSON(t, tc.Full); g != w {
			t.Errorf("%s:\n got %s\nwant %s", tc.Name, g, w)
		}
	}
	if _, ok := summary(map[string]any{"stats": map[string]any{"watching_minutes": math.Inf(1)}}); ok {
		t.Error("accepted an infinite count")
	}
}
