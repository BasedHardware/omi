package edgestore

import (
	"bytes"
	"errors"
	"image/color"
	"image/jpeg"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// provider is a loopback HTTP server standing in for the map provider. It records what was
// asked of it and answers as the test says.
type provider struct {
	*httptest.Server
	requests atomic.Int64
	lastURL  atomic.Value
}

func newProvider(t *testing.T, answer http.HandlerFunc) *provider {
	t.Helper()
	p := &provider{}
	p.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p.requests.Add(1)
		p.lastURL.Store(r.URL.String())
		answer(w, r)
	}))
	t.Cleanup(p.Close)
	return p
}

func image200(body []byte) http.HandlerFunc {
	return func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "image/png")
		if _, err := w.Write(body); err != nil {
			return
		}
	}
}

func renderRequest(t *testing.T, c drawCase) edge.RenderRequest {
	t.Helper()
	pins := c.pins(t)
	frame, fits := rules.FramePins(pins, c.Width, c.Height)
	if !fits {
		t.Fatalf("%s: pins do not fit", c.Name)
	}
	return edge.RenderRequest{Pins: pins, Frame: frame, Width: c.Width, Height: c.Height, Theme: c.Theme}
}

func newMaps(t *testing.T, origin, key string) *Maps {
	t.Helper()
	maps, err := NewMaps(MapsConfig{Origin: origin, Key: key})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(maps.Close)
	return maps
}

func TestRenderFetchesTheProviderImageAndDrawsThePinsAsPythonDoes(t *testing.T) {
	t.Parallel()
	c := drawCases(t)[0]
	p := newProvider(t, image200(testFile(t, "base_"+c.Name+".png")))
	req := renderRequest(t, c)
	got, err := newMaps(t, p.URL, "test-key").Render(t.Context(), apitest.CallForTest(t, "uid-test-1"), req)
	if err != nil {
		t.Fatalf("Render: %v", err)
	}
	samePixels(t, c.Name, decodePNG(t, got), decodePNG(t, testFile(t, "want_"+c.Name+".png")))
	want := rules.ProviderPath() + "?" + rules.ProviderQuery(req.Frame, req.Width, req.Height, req.Theme) + "&key=test-key"
	if asked := p.lastURL.Load(); asked != want || p.requests.Load() != 1 {
		t.Fatalf("provider was asked %d times, last for\n %v\nwant once for\n %s", p.requests.Load(), asked, want)
	}
}

func TestRenderJPEGProviderReturnsPinnedPNG(t *testing.T) {
	t.Parallel()
	c := drawCases(t)[0]
	var body bytes.Buffer
	if err := jpeg.Encode(&body, decodePNG(t, testFile(t, "base_"+c.Name+".png")), nil); err != nil {
		t.Fatal(err)
	}
	p := newProvider(t, func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "image/jpeg")
		if _, err := w.Write(body.Bytes()); err != nil {
			t.Error(err)
		}
	})
	got, err := newMaps(t, p.URL, "test-key").Render(t.Context(), apitest.CallForTest(t, "uid-test-1"), renderRequest(t, c))
	if err != nil {
		t.Fatal(err)
	}
	rendered := decodePNG(t, got)
	original, err := jpeg.Decode(bytes.NewReader(body.Bytes()))
	if err != nil {
		t.Fatal(err)
	}
	if rendered.Bounds() != original.Bounds() {
		t.Fatalf("render bounds = %v, want %v", rendered.Bounds(), original.Bounds())
	}
	// The single pin is centered. Its opaque center matches the Python fixture
	// even when JPEG compression changes the underlying map.
	want := decodePNG(t, testFile(t, "want_"+c.Name+".png"))
	if color.NRGBAModel.Convert(rendered.At(c.Width, c.Height)) != color.NRGBAModel.Convert(want.At(c.Width, c.Height)) {
		t.Error("missing center pin")
	}
	if color.NRGBAModel.Convert(rendered.At(0, 0)) != color.NRGBAModel.Convert(original.At(0, 0)) {
		t.Error("provider background changed outside the pin")
	}
}

func TestRenderClassifiesEveryProviderFailure(t *testing.T) {
	t.Parallel()
	base := testFile(t, "base_one_dark.png")
	wrongSize := testFile(t, "base_two_dark.png")
	cases := []struct {
		name   string
		answer http.HandlerFunc
		want   error
	}{
		{"an error status is a rejection", func(w http.ResponseWriter, _ *http.Request) { http.Error(w, "quota", http.StatusForbidden) }, edge.ErrMapProviderRejected},
		{"a 200 that is not an image is a rejection", func(w http.ResponseWriter, _ *http.Request) {
			w.Header().Set("Content-Type", "text/html")
			if _, err := w.Write(base); err != nil {
				return
			}
		}, edge.ErrMapProviderRejected},
		{"a redirect is a rejection, not followed", func(w http.ResponseWriter, r *http.Request) { http.Redirect(w, r, "/elsewhere", http.StatusFound) }, edge.ErrMapProviderRejected},
		{"an image flagged with the provider's warning header is degraded", func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("X-Staticmap-API-Warning", "for development purposes only")
			image200(base)(w, r)
		}, edge.ErrMapProviderDegraded},
		{"an image of the wrong size cannot take its pins", image200(wrongSize), edge.ErrMapRenderInvalid},
		{"a truncated JPEG cannot take its pins", image200([]byte{0xff, 0xd8, 0xff}), edge.ErrMapRenderInvalid},
		{"an image that does not decode cannot take its pins", image200([]byte("not a png")), edge.ErrMapRenderInvalid},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			p := newProvider(t, c.answer)
			_, err := newMaps(t, p.URL, "test-key").Render(t.Context(), apitest.CallForTest(t, "uid-test-1"), renderRequest(t, drawCases(t)[0]))
			if !errors.Is(err, c.want) {
				t.Fatalf("Render error = %v, want %v", err, c.want)
			}
			if p.requests.Load() != 1 {
				t.Fatalf("provider was asked %d times, want 1: a failure is not retried here", p.requests.Load())
			}
		})
	}
}

func TestRenderWithoutAKeyFailsBeforeAnyRequest(t *testing.T) {
	t.Parallel()
	p := newProvider(t, image200(testFile(t, "base_one_dark.png")))
	_, err := newMaps(t, p.URL, "").Render(t.Context(), apitest.CallForTest(t, "uid-test-1"), renderRequest(t, drawCases(t)[0]))
	if !errors.Is(err, edge.ErrMapKeyMissing) || p.requests.Load() != 0 {
		t.Fatalf("Render error = %v after %d requests; want ErrMapKeyMissing and none", err, p.requests.Load())
	}
}

func TestAnUnreachableProviderErrorNeverCarriesTheKey(t *testing.T) {
	t.Parallel()
	p := newProvider(t, image200(nil))
	origin := p.URL
	p.Close()
	_, err := newMaps(t, origin, "secret-key-value").Render(t.Context(), apitest.CallForTest(t, "uid-test-1"), renderRequest(t, drawCases(t)[0]))
	if !errors.Is(err, edge.ErrMapProviderUnreachable) {
		t.Fatalf("Render error = %v, want ErrMapProviderUnreachable", err)
	}
	if strings.Contains(err.Error(), "secret-key-value") || strings.Contains(err.Error(), "key=") {
		t.Fatalf("the error text holds the request URL: %q", err.Error())
	}
}

func TestNewMapsRefusesAnOriginThatIsNotAnOrigin(t *testing.T) {
	t.Parallel()
	for _, origin := range []string{"", "maps.googleapis.com", "ftp://maps.example", "https://maps.example/path"} {
		if _, err := NewMaps(MapsConfig{Origin: origin, Key: "k"}); err == nil {
			t.Errorf("NewMaps accepted origin %q", origin)
		}
	}
	if _, err := NewMaps(MapsConfig{Origin: MapsOrigin}); err != nil {
		t.Errorf("NewMaps refused the provider origin with no key: %v (a missing key fails each render, not start-up)", err)
	}
}
