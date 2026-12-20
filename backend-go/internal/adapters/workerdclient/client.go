// Package workerdclient binds a bounded GPU feed window to workerd v1.
package workerdclient

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strings"
	"sync/atomic"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Client shares one keep-alive transport across claims, renewals and settlement.
type Client struct {
	next    atomic.Uint64
	origin  string
	http    *http.Client
	token   func(context.Context) (string, error)
	objects Objects
	clock   clock.Clock
}

// New accepts an HTTPS origin and a refreshing service identity token source.
// An injected transport may carry private trust roots (including httptest TLS).
func New(origin string, token func(context.Context) (string, error), objects Objects, c clock.Clock, transport http.RoundTripper) (*Client, error) {
	u, err := url.Parse(origin)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.ForceQuery || (u.Path != "" && u.Path != "/") || token == nil || objects == nil || c == nil {
		return nil, errors.New("invalid compute client configuration")
	}
	if transport == nil {
		transport = &http.Transport{MaxIdleConnsPerHost: 32, IdleConnTimeout: 90 * time.Second, TLSHandshakeTimeout: 2 * time.Second, ForceAttemptHTTP2: true}
	}
	h := &http.Client{Transport: transport, Timeout: 5 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return &Client{origin: strings.TrimSuffix(origin, "/") + "/internal/batch/compute/", http: h, token: token, objects: objects, clock: c}, nil
}

// Close releases this client's idle connections.
func (c *Client) Close() { c.http.CloseIdleConnections() }

// ErrLost means workerd no longer accepts this attempt.
var ErrLost = errors.New("compute lease lost")

func (c *Client) call(ctx context.Context, action string, fields map[string]any, out any) error {
	return c.callAttempt(ctx, action, fields, out, false)
}

func (c *Client) callAttempt(ctx context.Context, action string, fields map[string]any, out any, first bool) error {
	fields["version"] = 1
	raw, err := json.Marshal(fields)
	if err != nil || len(raw) > 16<<10 {
		return errors.New("invalid compute request")
	}
	ctx, stop := context.WithTimeout(ctx, 6*time.Second)
	defer stop()
	for attempt := 0; ; attempt++ {
		status, body, err := c.post(ctx, action, raw, first && attempt == 0)
		if err != nil {
			return err
		}
		if status == 409 || status == 410 {
			return ErrLost
		}
		if status == http.StatusOK {
			return decode(body, out)
		}
		// Never retry a claim, a consuming grant or a non-idempotent settlement.
		if status < 500 || status >= 600 || attempt >= 2 || (action != "heartbeat" && action != "recheck" && action != "complete") {
			return errors.New("compute request refused")
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-c.clock.After((50 * time.Millisecond) << attempt):
		}
	}
}

func (c *Client) post(ctx context.Context, action string, raw []byte, first bool) (int, []byte, error) {
	token, err := c.token(ctx)
	if err != nil || token == "" {
		return 0, nil, errors.New("compute identity unavailable")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.origin+action, bytes.NewReader(raw))
	if err != nil {
		return 0, nil, errors.New("invalid compute request")
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", "application/json")
	if first {
		req.Header.Set("X-Omi-First-GPU-Check", "1")
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return 0, nil, errors.New("compute transport unavailable")
	}
	const maxReply = 256 << 10
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxReply+1))
	if closeErr := resp.Body.Close(); err != nil || closeErr != nil || len(body) > maxReply {
		return 0, nil, errors.New("invalid compute response")
	}
	return resp.StatusCode, body, nil
}

func decode(body []byte, out any) error {
	var v struct {
		Version int `json:"version"`
	}
	d := json.NewDecoder(bytes.NewReader(body))
	d.DisallowUnknownFields()
	if json.Unmarshal(body, &v) != nil || v.Version != 1 || d.Decode(out) != nil {
		return errors.New("invalid compute receipt")
	}
	return nil
}

// RequireRecheck verifies the v1 route before spending a one-shot authorization.
// An empty identity list is rejected by the handler before any access to a lease.
func (c *Client) RequireRecheck(ctx context.Context) error {
	ctx, stop := context.WithTimeout(ctx, 5*time.Second)
	defer stop()
	status, body, err := c.post(ctx, "recheck", []byte(`{"version":1,"leases":[]}`), false)
	var reply struct {
		Version int    `json:"version"`
		Error   string `json:"error"`
	}
	if err != nil || status != http.StatusBadRequest || decode(body, &reply) != nil || reply.Error != http.StatusText(http.StatusBadRequest) {
		return errors.New("workerd v1 recheck route required")
	}
	return nil
}
