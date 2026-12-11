package rules

import (
	"math"
	"sort"
	"strconv"
)

// Theme is the map colour scheme. The set is closed.
type Theme string

// The themes. Builds that send none get dark, the only look they ever rendered.
const (
	ThemeDark  Theme = "dark"
	ThemeLight Theme = "light"
)

// Themes lists every theme.
func Themes() []Theme { return []Theme{ThemeDark, ThemeLight} }

const (
	mapScale     = 2
	tilePx       = 256
	streetZoom   = 15
	fitMarginPx  = 24
	providerPath = "/maps/api/staticmap"
)

// ProviderPath is the Static Maps path under the provider's origin.
func ProviderPath() string { return providerPath }

// Frame is where a render is centred and how far it is zoomed.
type Frame struct {
	Center Pin
	Zoom   int
}

// world is a Web Mercator position as a fraction of the world, 0..1 on each axis. A
// latitude past the projection's edge lands on it (utils/static_map.py:169-173).
func world(p Pin) (x, y float64) {
	limit := math.Tanh(math.Pi)
	sinLat := math.Min(math.Max(math.Sin(p.Lat*math.Pi/180), -limit), limit)
	return (p.Lng + 180) / 360, 0.5 - math.Log((1+sinLat)/(1-sinLat))/(4*math.Pi)
}

// mod1 is Python's x % 1: the result is never negative.
func mod1(x float64) float64 {
	m := math.Mod(x, 1)
	if m < 0 {
		m++
	}
	return m
}

// wrapped is a world-x offset taken the short way round the antimeridian, in [-0.5, 0.5).
func wrapped(dx float64) float64 { return mod1(dx+0.5) - 0.5 }

func fromWorld(x, y float64) Pin {
	return Pin{Lat: math.Atan(math.Sinh(math.Pi*(1-2*y))) * 180 / math.Pi, Lng: x*360 - 180}
}

// FramePins chooses the render's centre and zoom (utils/static_map.py:185-210): one pin is
// centred at street zoom; several get the closest zoom, at most street zoom, that keeps
// every pin a margin inside the frame. It returns false when they do not fit at zoom 0.
func FramePins(pins []Pin, width, height int) (Frame, bool) {
	if len(pins) == 1 {
		return Frame{Center: pins[0], Zoom: streetZoom}, true
	}
	xs := make([]float64, len(pins))
	minY, maxY := math.Inf(1), math.Inf(-1)
	for i, pin := range pins {
		x, y := world(pin)
		xs[i] = x
		minY, maxY = math.Min(minY, y), math.Max(maxY, y)
	}
	sort.Float64s(xs)
	// The pins cover the world minus its widest empty stretch of longitude, so pins either
	// side of the antimeridian frame as neighbours. On a tie the stretch across it wins.
	last := len(xs) - 1
	widest, widestGap := last, xs[0]+1-xs[last]
	for i := range last {
		if gap := xs[i+1] - xs[i]; gap > widestGap {
			widest, widestGap = i, gap
		}
	}
	spanX, spanY := 1-widestGap, maxY-minY
	centerX := mod1(xs[(widest+1)%len(xs)] + spanX/2)
	roomX := float64(max(width-2*fitMarginPx, 1))
	roomY := float64(max(height-2*fitMarginPx, 1))
	fits := func(zoom int) bool {
		scale := tilePx * math.Pow(2, float64(zoom))
		return spanX*scale <= roomX && spanY*scale <= roomY
	}
	zoom := streetZoom
	for zoom > 0 && !fits(zoom) {
		zoom--
	}
	if !fits(zoom) {
		return Frame{}, false
	}
	return Frame{Center: fromWorld(centerX, (minY+maxY)/2), Zoom: zoom}, true
}

// Point is a position in the render's scale=2 pixels.
type Point struct {
	X float64
	Y float64
}

// PinPixels says where each pin lands in the render (utils/static_map.py:213-225).
func PinPixels(pins []Pin, frame Frame, width, height int) []Point {
	centerX, centerY := world(frame.Center)
	worldPx := tilePx * math.Pow(2, float64(frame.Zoom)) * mapScale
	points := make([]Point, len(pins))
	for i, pin := range pins {
		x, y := world(pin)
		points[i] = Point{
			X: float64(width*mapScale)/2 + wrapped(x-centerX)*worldPx,
			Y: float64(height*mapScale)/2 + (y-centerY)*worldPx,
		}
	}
	return points
}

// ProviderQuery is the provider request's query string without the key
// (utils/static_map.py:293-298). The provider draws no marker: the adapter draws the dots.
func ProviderQuery(frame Frame, width, height int, theme Theme) string {
	return "center=" + strconv.FormatFloat(frame.Center.Lat, 'f', 6, 64) +
		"," + strconv.FormatFloat(frame.Center.Lng, 'f', 6, 64) +
		"&zoom=" + strconv.Itoa(frame.Zoom) +
		"&size=" + strconv.Itoa(width) + "x" + strconv.Itoa(height) +
		"&scale=" + strconv.Itoa(mapScale) + "&format=png&" + styles(theme)
}

// RenderSize is the pixel size the provider must return for a frame of width x height.
func RenderSize(width, height int) (int, int) { return width * mapScale, height * mapScale }
