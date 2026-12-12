package rules

import (
	"math"
	"testing"
)

type pinVector struct {
	Input   string      `json:"input"`
	OK      bool        `json:"ok"`
	Pins    [][2]string `json:"pins"`
	Payload string      `json:"payload"`
}

func TestParsePinsMatchesPythonOnEveryVector(t *testing.T) {
	t.Parallel()
	for _, v := range readVectors[[]pinVector](t, "pins.json") {
		pins, ok := ParsePins(v.Input)
		if ok != v.OK {
			t.Errorf("ParsePins(%q) ok = %v, Python %v", v.Input, ok, v.OK)
			continue
		}
		if !ok {
			continue
		}
		if len(pins) != len(v.Pins) {
			t.Errorf("ParsePins(%q) gave %d pins, Python %d", v.Input, len(pins), len(v.Pins))
			continue
		}
		for i, pin := range pins {
			if PyFloatRepr(pin.Lat) != v.Pins[i][0] || PyFloatRepr(pin.Lng) != v.Pins[i][1] {
				t.Errorf("ParsePins(%q)[%d] = %v, Python %v", v.Input, i, pin, v.Pins[i])
			}
		}
		// The payload names the shared cache entry: one differing byte splits the cache.
		if got := CacheKeyPayload(pins, 320, 200, ThemeDark); got != v.Payload {
			t.Errorf("CacheKeyPayload for %q:\n got %s\nwant %s", v.Input, got, v.Payload)
		}
	}
}

func TestParsePinsRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		raw  string
		want []Pin
	}{
		{"an empty value is refused", "", nil},
		{"a chunk without two parts is refused", "1,2,3", nil},
		{"a latitude past 90 is refused", "90.0001,0", nil},
		{"a longitude past 180 is refused", "0,-180.0001", nil},
		{"not-a-number is refused, not passed through the bounds", "nan,0", nil},
		{"coordinates are quantized to four decimals", "37.77494,-122.41946", []Pin{{37.7749, -122.4195}}},
		{"repeats after quantizing are dropped", "1.00001,1|1.00002,1", []Pin{{1, 1}}},
		{"pins are sorted so order does not split the cache", "2,2|1,1", []Pin{{1, 1}, {2, 2}}},
		{"a number in non-ASCII digits is refused", "١٢,3", nil},
		{"a non-breaking space is not trimmed", "1\u00a0,2", nil},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			got, ok := ParsePins(c.raw)
			if ok != (c.want != nil) || len(got) != len(c.want) {
				t.Fatalf("ParsePins(%q) = %v, %v; want %v", c.raw, got, ok, c.want)
			}
			for i := range got {
				if got[i] != c.want[i] {
					t.Fatalf("ParsePins(%q)[%d] = %v, want %v", c.raw, i, got[i], c.want[i])
				}
			}
		})
	}
}

func TestParsePinsStopsReadingAtFiftyPins(t *testing.T) {
	t.Parallel()
	raw := ""
	for i := range 50 {
		raw += PyFloatRepr(float64(i)) + ",0|"
	}
	pins, ok := ParsePins(raw + "this chunk is never read")
	if !ok || len(pins) != 50 {
		t.Fatalf("got %d pins, ok=%v; want 50 pins and the trailing chunk ignored", len(pins), ok)
	}
}

func TestEffectiveDimensionsMatchesPython(t *testing.T) {
	t.Parallel()
	type vector struct {
		W   int    `json:"w"`
		H   int    `json:"h"`
		Out [2]int `json:"out"`
	}
	for _, v := range readVectors[[]vector](t, "dims.json") {
		w, h := EffectiveDimensions(v.W, v.H)
		if w != v.Out[0] || h != v.Out[1] {
			t.Errorf("EffectiveDimensions(%d, %d) = %d, %d; Python %v", v.W, v.H, w, h, v.Out)
		}
	}
}

func TestEffectiveDimensionsKeepsTheAspectRatioUnderTheProviderLimit(t *testing.T) {
	t.Parallel()
	w, h := EffectiveDimensions(1280, 640)
	if w != 640 || h != 320 {
		t.Fatalf("EffectiveDimensions(1280, 640) = %d, %d; want 640, 320", w, h)
	}
}

func TestPyFloatReprMatchesPython(t *testing.T) {
	t.Parallel()
	type vector struct {
		Bits string `json:"bits"`
		Repr string `json:"repr"`
	}
	for _, v := range readVectors[[]vector](t, "float_repr.json") {
		value := pyFloat(t, v.Repr)
		if got := PyFloatRepr(value); got != v.Repr {
			t.Errorf("PyFloatRepr(%s) = %q, Python %q", v.Bits, got, v.Repr)
		}
	}
	for value, want := range map[float64]string{math.Inf(1): "inf", math.Inf(-1): "-inf"} {
		if got := PyFloatRepr(value); got != want {
			t.Errorf("PyFloatRepr(%v) = %q, want %q", value, got, want)
		}
	}
	if got := PyFloatRepr(math.NaN()); got != "nan" {
		t.Errorf("PyFloatRepr(NaN) = %q, want nan", got)
	}
}
