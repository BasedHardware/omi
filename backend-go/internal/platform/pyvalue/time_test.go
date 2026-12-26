package pyvalue

import (
	"encoding/json"
	"math"
	"os"
	"testing"
	"time"
)

func TestPydanticTime(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/values.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases struct {
		Epochs [][2]json.RawMessage `json:"epochs"`
		Times  [][2]json.RawMessage `json:"times"`
	}
	if err = json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	check := func(pair [2]json.RawMessage, stamp time.Time, naive, ok bool) {
		t.Helper()
		var want *string
		if decodeErr := json.Unmarshal(pair[1], &want); decodeErr != nil {
			t.Fatal(decodeErr)
		}
		if ok != (want != nil) || ok && DateTime(stamp, naive) != *want {
			t.Errorf("%s: got %s, valid %v, want %s", pair[0], DateTime(stamp, naive), ok, pair[1])
		}
	}
	for _, pair := range cases.Epochs {
		var raw float64
		if err = json.Unmarshal(pair[0], &raw); err != nil {
			t.Fatal(err)
		}
		stamp, ok := Epoch(raw)
		check(pair, stamp, false, ok)
	}
	for _, pair := range cases.Times {
		var raw string
		if err = json.Unmarshal(pair[0], &raw); err != nil {
			t.Fatal(err)
		}
		stamp, naive, ok := ParseStoredTime(raw)
		check(pair, stamp, naive, ok)
	}
	for _, raw := range []float64{math.NaN(), math.Inf(1), math.Inf(-1)} {
		if _, ok := Epoch(raw); ok {
			t.Errorf("accepted %v", raw)
		}
	}
}
