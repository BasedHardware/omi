package edgestore

import (
	"bytes"
	"encoding/json"
	"image"
	"image/color"
	"image/png"
	"os"
	"path/filepath"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
)

// drawCase is one row of testdata/draw.json, written by testdata/gen_pins.py from Python's
// draw_pins. base_<name>.png is the stand-in provider render and want_<name>.png is what
// Python returned for it.
type drawCase struct {
	Name     string      `json:"name"`
	Width    int         `json:"width"`
	Height   int         `json:"height"`
	Theme    rules.Theme `json:"theme"`
	Pins     [][2]string `json:"pins"`
	WantMode string      `json:"want_mode"`
}

func (c drawCase) pins(t *testing.T) []rules.Pin {
	t.Helper()
	pins := make([]rules.Pin, len(c.Pins))
	for i, pair := range c.Pins {
		lat, err := strconv.ParseFloat(pair[0], 64)
		if err != nil {
			t.Fatal(err)
		}
		lng, err := strconv.ParseFloat(pair[1], 64)
		if err != nil {
			t.Fatal(err)
		}
		pins[i] = rules.Pin{Lat: lat, Lng: lng}
	}
	return pins
}

func drawCases(t *testing.T) []drawCase {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("testdata", "draw.json"))
	if err != nil {
		t.Fatal(err)
	}
	var cases []drawCase
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	if len(cases) < 8 {
		t.Fatalf("only %d draw cases: regenerate testdata", len(cases))
	}
	return cases
}

func testFile(t *testing.T, name string) []byte {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func decodePNG(t *testing.T, raw []byte) image.Image {
	t.Helper()
	img, err := png.Decode(bytes.NewReader(raw))
	if err != nil {
		t.Fatalf("decode: %v", err)
	}
	return img
}

// samePixels fails the test at the first pixel where two images differ.
func samePixels(t *testing.T, name string, got, want image.Image) {
	t.Helper()
	a, b := toNRGBA(got), toNRGBA(want)
	if a.Rect != b.Rect {
		t.Fatalf("%s: size %v, Python %v", name, a.Rect, b.Rect)
	}
	for i := range a.Pix {
		if a.Pix[i] != b.Pix[i] {
			pixel := i / 4
			t.Fatalf("%s: pixel (%d,%d) channel %d = %d, Python %d", name, pixel%a.Rect.Dx(), pixel/a.Rect.Dx(), i%4, a.Pix[i], b.Pix[i])
		}
	}
}

func TestDrawPinsMatchesPythonPixelForPixel(t *testing.T) {
	t.Parallel()
	pinSprites, err := sprites()
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range drawCases(t) {
		pins := c.pins(t)
		frame, fits := rules.FramePins(pins, c.Width, c.Height)
		if !fits {
			t.Fatalf("%s: pins do not fit", c.Name)
		}
		w, h := rules.RenderSize(c.Width, c.Height)
		got, err := drawPins(testFile(t, "base_"+c.Name+".png"), pinSprites[c.Theme], rules.PinPixels(pins, frame, c.Width, c.Height), w, h)
		if err != nil {
			t.Fatalf("%s: %v", c.Name, err)
		}
		decoded := decodePNG(t, got)
		samePixels(t, c.Name, decoded, decodePNG(t, testFile(t, "want_"+c.Name+".png")))
		// Python keeps the result an 8-bit palette exactly when it has at most 256 colours.
		if _, paletted := decoded.(*image.Paletted); paletted != (c.WantMode == "P") {
			t.Errorf("%s: paletted = %v, Python mode %s", c.Name, paletted, c.WantMode)
		}
	}
}

func TestDrawPinsRefusesARenderOfAnotherSizeOrFormat(t *testing.T) {
	t.Parallel()
	pinSprites, err := sprites()
	if err != nil {
		t.Fatal(err)
	}
	base := testFile(t, "base_one_dark.png")
	points := []rules.Point{{X: 64, Y: 64}}
	if _, err := drawPins(base, pinSprites[rules.ThemeDark], points, 640, 400); err == nil {
		t.Error("a 128x128 render was accepted for a 640x400 frame: its pins would land in the wrong place")
	}
	if _, err := drawPins([]byte("<html>quota exceeded</html>"), pinSprites[rules.ThemeDark], points, 128, 128); err == nil {
		t.Error("a body that is not a PNG was accepted")
	}
}

func TestDrawPinsClipsASpriteAtTheBottomOfTheRender(t *testing.T) {
	t.Parallel()
	base := testFile(t, "base_one_dark.png")
	sprite := image.NewNRGBA(image.Rect(0, 0, 3, 3))
	ink := color.NRGBA{R: 255, A: 255}
	sprite.SetNRGBA(1, 1, ink)
	sprite.SetNRGBA(1, 2, ink)

	png, err := drawPins(base, sprite, []rules.Point{{X: 64, Y: 127}}, 128, 128)
	if err != nil {
		t.Fatal(err)
	}
	got := decodePNG(t, png)
	if got.Bounds() != image.Rect(0, 0, 128, 128) {
		t.Fatalf("render bounds = %v, want 128×128", got.Bounds())
	}
	if pixel := color.NRGBAModel.Convert(got.At(64, 127)); pixel != ink {
		t.Errorf("bottom-row pin pixel = %v, want %v", pixel, ink)
	}
}

func TestEmbeddedSpritesAreTheSizePythonDraws(t *testing.T) {
	t.Parallel()
	pinSprites, err := sprites()
	if err != nil {
		t.Fatal(err)
	}
	for _, theme := range rules.Themes() {
		if got := pinSprites[theme].Bounds(); got.Dx() != 68 || got.Dy() != 68 {
			t.Errorf("%s sprite is %v, want 68x68", theme, got)
		}
	}
}
