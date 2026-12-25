package rules

import (
	"math"
	"strconv"
	"testing"
)

type frameVector struct {
	Pins     [][2]string `json:"pins"`
	W        int         `json:"w"`
	H        int         `json:"h"`
	Fits     bool        `json:"fits"`
	Zoom     int         `json:"zoom"`
	Center   [2]string   `json:"center"`
	Pixels   [][2]int    `json:"pixels"`
	URLDark  string      `json:"url_dark"`
	URLLight string      `json:"url_light"`
}

func TestFramePinsMatchesPythonOnEveryVector(t *testing.T) {
	t.Parallel()
	const origin = "https://maps.googleapis.com"
	for i, v := range readVectors[[]frameVector](t, "frames.json") {
		pins := pinsFrom(t, v.Pins)
		frame, ok := FramePins(pins, v.W, v.H)
		if ok != v.Fits {
			t.Errorf("vector %d: fits = %v, Python %v", i, ok, v.Fits)
			continue
		}
		if !ok {
			continue
		}
		lat := strconv.FormatFloat(frame.Center.Lat, 'f', 6, 64)
		lng := strconv.FormatFloat(frame.Center.Lng, 'f', 6, 64)
		if frame.Zoom != v.Zoom || lat != v.Center[0] || lng != v.Center[1] {
			t.Errorf("vector %d: frame = %s,%s zoom %d; Python %v zoom %d", i, lat, lng, frame.Zoom, v.Center, v.Zoom)
		}
		for j, point := range PinPixels(pins, frame, v.W, v.H) {
			// Python rounds half to even when it places the sprite.
			x, y := int(math.RoundToEven(point.X)), int(math.RoundToEven(point.Y))
			if x != v.Pixels[j][0] || y != v.Pixels[j][1] {
				t.Errorf("vector %d pin %d: pixel = %d,%d; Python %v", i, j, x, y, v.Pixels[j])
			}
		}
		for theme, want := range map[Theme]string{ThemeDark: v.URLDark, ThemeLight: v.URLLight} {
			got := origin + ProviderPath() + "?" + ProviderQuery(frame, v.W, v.H, theme) + "&key=KEY"
			if got != want {
				t.Errorf("vector %d %s url:\n got %s\nwant %s", i, theme, got, want)
			}
		}
	}
}

func TestFramePinsRules(t *testing.T) {
	t.Parallel()
	t.Run("one pin is centred at street zoom", func(t *testing.T) {
		t.Parallel()
		frame, ok := FramePins([]Pin{{37.7749, -122.4194}}, 320, 200)
		if !ok || frame.Zoom != 15 || frame.Center != (Pin{37.7749, -122.4194}) {
			t.Fatalf("frame = %+v, ok = %v", frame, ok)
		}
	})
	t.Run("pins either side of the antimeridian frame as neighbours", func(t *testing.T) {
		t.Parallel()
		frame, ok := FramePins([]Pin{{0, 179.9}, {0, -179.9}}, 320, 200)
		if !ok || frame.Zoom < 8 || math.Abs(math.Abs(frame.Center.Lng)-180) > 0.001 {
			t.Fatalf("frame = %+v, ok = %v; want a close zoom centred on the antimeridian", frame, ok)
		}
	})
	t.Run("pins too far apart for the size do not fit", func(t *testing.T) {
		t.Parallel()
		if frame, ok := FramePins([]Pin{{85, 0}, {-85, 0}}, 64, 64); ok {
			t.Fatalf("frame = %+v; want no fit", frame)
		}
	})
}

func TestThemesAreTheTwoTheRouteAccepts(t *testing.T) {
	t.Parallel()
	got := Themes()
	if len(got) != 2 || got[0] != ThemeDark || got[1] != ThemeLight {
		t.Fatalf("Themes() = %v", got)
	}
	if w, h := RenderSize(320, 200); w != 640 || h != 400 {
		t.Fatalf("RenderSize(320, 200) = %d, %d; want 640, 400", w, h)
	}
}
