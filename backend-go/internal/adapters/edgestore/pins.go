package edgestore

import (
	"bytes"
	_ "embed" // the pin sprites
	"errors"
	"image"
	"image/color"
	_ "image/jpeg" // Register JPEG provider renders for image.Decode.
	"image/png"
	"math"
	"sort"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
)

// The pin sprites are the images Python's _pin_sprite draws (utils/static_map.py:228-247):
// a disc in the theme's ink, ringed in the opposite colour, with a soft shadow. They are
// embedded, not redrawn, so every pixel of a Go render is Python's. testdata/gen_pins.py
// writes them from that function; run it again when the function changes.
var (
	//go:embed pin_dark.png
	pinDarkPNG []byte
	//go:embed pin_light.png
	pinLightPNG []byte
)

var errRender = errors.New("edgestore: render is not an image of the expected size")

// loadSprite decodes an embedded sprite into straight-alpha pixels.
func loadSprite(raw []byte) (*image.NRGBA, error) {
	decoded, err := png.Decode(bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	return toNRGBA(decoded), nil
}

func sprites() (map[rules.Theme]*image.NRGBA, error) {
	dark, err := loadSprite(pinDarkPNG)
	if err != nil {
		return nil, err
	}
	light, err := loadSprite(pinLightPNG)
	if err != nil {
		return nil, err
	}
	return map[rules.Theme]*image.NRGBA{rules.ThemeDark: dark, rules.ThemeLight: light}, nil
}

// toNRGBA copies any decoded image into straight-alpha 8-bit pixels.
func toNRGBA(src image.Image) *image.NRGBA {
	bounds := src.Bounds()
	out := image.NewNRGBA(image.Rect(0, 0, bounds.Dx(), bounds.Dy()))
	for y := range bounds.Dy() {
		for x := range bounds.Dx() {
			out.Set(x, y, color.NRGBAModel.Convert(src.At(bounds.Min.X+x, bounds.Min.Y+y)))
		}
	}
	return out
}

// drawPins draws each pin's dot onto a provider render, JPEG or PNG in and PNG out
// (utils/static_map.py:250-270). The render must be exactly width x height pixels: the pins
// are placed in that frame, and on any other size they would land in the wrong place.
func drawPins(render []byte, sprite *image.NRGBA, points []rules.Point, width, height int) ([]byte, error) {
	config, format, err := image.DecodeConfig(bytes.NewReader(render))
	if err != nil || (format != "png" && format != "jpeg") || config.Width != width || config.Height != height {
		return nil, errRender
	}
	decoded, _, err := image.Decode(bytes.NewReader(render))
	if err != nil {
		return nil, errRender
	}
	canvas := toNRGBA(decoded)
	// Python converts the render to RGB first: the colour is kept and any alpha dropped.
	for i := 3; i < len(canvas.Pix); i += 4 {
		canvas.Pix[i] = 0xff
	}
	offset := sprite.Bounds().Dx() / 2
	for _, point := range points {
		// Python rounds half to even.
		paste(canvas, sprite, int(math.RoundToEven(point.X))-offset, int(math.RoundToEven(point.Y))-offset)
	}
	var out bytes.Buffer
	if err := png.Encode(&out, compact(canvas)); err != nil {
		return nil, errRender
	}
	return out.Bytes(), nil
}

// paste blends the sprite over the canvas at (left, top), clipped to the canvas, with
// Pillow's integer blend so the result equals Image.paste(sprite, box, sprite).
func paste(canvas, sprite *image.NRGBA, left, top int) {
	size := sprite.Bounds()
	for sy := range size.Dy() {
		for sx := range size.Dx() {
			x, y := left+sx, top+sy
			if x < 0 || y < 0 || x >= canvas.Rect.Dx() || y >= canvas.Rect.Dy() {
				continue
			}
			src := sprite.Pix[sprite.PixOffset(sx, sy):]
			dst := canvas.Pix[canvas.PixOffset(x, y):]
			alpha := uint32(src[3])
			for channel := range 3 {
				mixed := uint32(dst[channel])*(255-alpha) + uint32(src[channel])*alpha + 128
				// The blend of two 8-bit values is at most 255.
				if blended := ((mixed >> 8) + mixed) >> 8; blended <= math.MaxUint8 {
					dst[channel] = uint8(blended)
				}
			}
		}
	}
}

// compact returns the image as an 8-bit palette when it has at most 256 colours, as Python
// does: the provider sends a palette PNG and the pins add only a few greys, so the result
// usually still fits, and is about 40% smaller. The pixels are the same either way.
func compact(img *image.NRGBA) image.Image {
	index := map[color.NRGBA]uint8{}
	var palette []color.NRGBA
	for i := 0; i < len(img.Pix); i += 4 {
		c := color.NRGBA{R: img.Pix[i], G: img.Pix[i+1], B: img.Pix[i+2], A: 0xff}
		if _, seen := index[c]; seen {
			continue
		}
		if len(palette) == 256 {
			return img
		}
		index[c] = 0
		palette = append(palette, c)
	}
	sort.Slice(palette, func(i, j int) bool {
		a, b := palette[i], palette[j]
		return uint32(a.R)<<16|uint32(a.G)<<8|uint32(a.B) < uint32(b.R)<<16|uint32(b.G)<<8|uint32(b.B)
	})
	colors := make(color.Palette, len(palette))
	for i, c := range palette {
		index[c] = uint8(i)
		colors[i] = c
	}
	out := image.NewPaletted(img.Rect, colors)
	for i, j := 0, 0; i < len(img.Pix); i, j = i+4, j+1 {
		out.Pix[j] = index[color.NRGBA{R: img.Pix[i], G: img.Pix[i+1], B: img.Pix[i+2], A: 0xff}]
	}
	return out
}
