package edgestore

import (
	"bytes"
	"context"
	"errors"
	"net/http"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Metrics is the process's metrics in the Prometheus text format, for GET /metrics. It
// writes with the registry's own handler, so the format is exactly what a scraper of the
// server's operations listener reads.
type Metrics struct {
	handler http.Handler
}

// ErrNoRegistry is returned by Expose when the binary gave no registry.
var ErrNoRegistry = errors.New("edgestore: no metrics registry")

// NewMetrics returns the exposition of everything g gathers. A nil g is a binary that has
// no registry to give: every Expose then fails with ErrNoRegistry, never an empty page.
func NewMetrics(g prometheus.Gatherer) *Metrics {
	if g == nil {
		return &Metrics{}
	}
	return &Metrics{handler: promhttp.HandlerFor(g, promhttp.HandlerOpts{})}
}

// captured is the response the registry's handler writes.
type captured struct {
	header http.Header
	status int
	body   bytes.Buffer
}

func (c *captured) Header() http.Header         { return c.header }
func (c *captured) WriteHeader(status int)      { c.status = status }
func (c *captured) Write(p []byte) (int, error) { return c.body.Write(p) }

// Expose gathers the metrics and returns them with their content type.
func (m *Metrics) Expose(ctx context.Context, call apix.Call) (string, []byte, error) {
	if err := call.Err(); err != nil {
		return "", nil, err
	}
	if m.handler == nil {
		return "", nil, ErrNoRegistry
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, "/metrics", http.NoBody)
	if err != nil {
		return "", nil, err
	}
	out := &captured{header: http.Header{}, status: http.StatusOK}
	m.handler.ServeHTTP(out, request)
	if out.status != http.StatusOK {
		return "", nil, errors.New("edgestore: the metrics registry could not be gathered")
	}
	return out.header.Get("Content-Type"), out.body.Bytes(), nil
}
