package edgestore

import (
	"context"
	"errors"
	"image"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	// MapsOrigin is the Static Maps provider.
	MapsOrigin = "https://maps.googleapis.com"
	// mapsTimeout and mapsConcurrent are Python's client timeout and semaphore
	// (utils/http_client.py:438-439,585-593).
	mapsTimeout    = 10 * time.Second
	mapsConnect    = 2 * time.Second
	mapsConcurrent = 8
	// renderLimit bounds a provider body. The largest render (1280x1280) is far smaller.
	renderLimit = 16 << 20
)

// MapsConfig says how to reach the map provider.
type MapsConfig struct {
	// Origin is the provider's origin; MapsOrigin in production.
	Origin string
	// Key is the provider API key. Empty means every render fails with ErrMapKeyMissing.
	Key string
}

// Maps renders a map: one paid request to the provider, then the pins drawn on the image.
// At most eight requests are in flight per process. An error from here never carries the
// request URL, which holds the key.
type Maps struct {
	origin  string
	key     string
	http    *http.Client
	slots   chan struct{}
	sprites map[rules.Theme]*image.NRGBA
}

// NewMaps builds the renderer. It opens no connection.
func NewMaps(cfg MapsConfig) (*Maps, error) {
	origin, err := url.Parse(cfg.Origin)
	if err != nil || origin.Host == "" || (origin.Scheme != "https" && origin.Scheme != "http") || origin.Path != "" {
		return nil, errors.New("edgestore: the map provider origin must be an http(s) origin with no path")
	}
	pins, err := sprites()
	if err != nil {
		return nil, err
	}
	dialer := &net.Dialer{Timeout: mapsConnect}
	return &Maps{
		origin: cfg.Origin, key: cfg.Key, sprites: pins,
		slots: make(chan struct{}, mapsConcurrent),
		http: &http.Client{
			Timeout: mapsTimeout,
			Transport: &http.Transport{
				DialContext: dialer.DialContext, TLSHandshakeTimeout: mapsConnect,
				MaxIdleConns: 4, MaxIdleConnsPerHost: 4, IdleConnTimeout: 90 * time.Second,
			},
			// A redirect is not a render.
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}, nil
}

// Close releases idle connections.
func (m *Maps) Close() { m.http.CloseIdleConnections() }

// Render fetches the map for req and draws its pins (utils/static_map.py:339-391). It
// returns a finished PNG or one of edge's ErrMap errors; a request that has ended returns
// the context's error instead.
func (m *Maps) Render(ctx context.Context, call apix.Call, req edge.RenderRequest) ([]byte, error) {
	if m.key == "" {
		return nil, edge.ErrMapKeyMissing
	}
	if err := call.Err(); err != nil {
		return nil, err
	}
	select {
	case m.slots <- struct{}{}:
		defer func() { <-m.slots }()
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	render, err := m.fetch(ctx, req)
	if err != nil {
		return nil, err
	}
	width, height := rules.RenderSize(req.Width, req.Height)
	points := rules.PinPixels(req.Pins, req.Frame, req.Width, req.Height)
	out, err := drawPins(render, m.sprites[req.Theme], points, width, height)
	if err != nil {
		// A render without its pins would mislead; it fails like any other bad render.
		return nil, edge.ErrMapRenderInvalid
	}
	return out, nil
}

// fetch makes the provider request and returns the image bytes it accepts.
func (m *Maps) fetch(ctx context.Context, req edge.RenderRequest) ([]byte, error) {
	target := m.origin + rules.ProviderPath() + "?" +
		rules.ProviderQuery(req.Frame, req.Width, req.Height, req.Theme) + "&key=" + url.QueryEscape(m.key)
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, target, http.NoBody)
	if err != nil {
		return nil, edge.ErrMapProviderUnreachable
	}
	response, err := m.http.Do(request)
	if err != nil {
		if ctxErr := ctx.Err(); ctxErr != nil {
			return nil, ctxErr
		}
		// The transport error names the URL, and the URL holds the key: it is dropped.
		return nil, edge.ErrMapProviderUnreachable
	}
	body, err := accepted(response)
	// Empty what was not read so the connection can be reused, then close it. As in
	// internal/platform/httpx, a body that cannot be closed is a transport failure.
	_, drainErr := io.Copy(io.Discard, io.LimitReader(response.Body, renderLimit))
	closeErr := response.Body.Close()
	if err == nil && (drainErr != nil || closeErr != nil) {
		return nil, edge.ErrMapProviderUnreachable
	}
	return body, err
}

// accepted returns the image bytes of a provider response, or why it is refused.
func accepted(response *http.Response) ([]byte, error) {
	if response.StatusCode != http.StatusOK || !strings.HasPrefix(response.Header.Get("Content-Type"), "image/") {
		return nil, edge.ErrMapProviderRejected
	}
	// The provider serves degraded renders (the "for development purposes only" watermark)
	// as a normal 200 image, flagged only by this header. One must never be cached.
	if response.Header.Get("X-Staticmap-API-Warning") != "" {
		return nil, edge.ErrMapProviderDegraded
	}
	body, err := io.ReadAll(io.LimitReader(response.Body, renderLimit+1))
	if err != nil {
		return nil, edge.ErrMapProviderUnreachable
	}
	if len(body) > renderLimit {
		return nil, edge.ErrMapProviderRejected
	}
	return body, nil
}
