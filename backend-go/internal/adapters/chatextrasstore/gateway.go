package chatextrasstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

var errGateway = errors.New("chat provider unavailable")

// ChatGateway shares the managed gateway's concurrency limit and short circuit across requests.
type ChatGateway struct {
	endpoint, token string
	client          http.Client
	slots           chan struct{}
	clock           clock.Clock
	mu              sync.Mutex
	failures        int
	openUntil       time.Time
}

// NewChatGateway accepts only the configured internal gateway, without redirects or retries.
func NewChatGateway(base, token string, c clock.Clock) (*ChatGateway, error) {
	u, err := url.Parse(base)
	if err != nil || u.Hostname() == "" || (u.Scheme != "https" && u.Scheme != "http") || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.ForceQuery || token == "" {
		return nil, errGateway
	}
	client := http.Client{Transport: &http.Transport{
		DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
			d := net.Dialer{Timeout: 3 * time.Second}
			conn, err := d.DialContext(ctx, network, address)
			if err != nil {
				return nil, err
			}
			return gatewayConn{conn, c}, nil
		},
		TLSHandshakeTimeout: 3 * time.Second, ResponseHeaderTimeout: 20 * time.Second, IdleConnTimeout: 5 * time.Second, MaxIdleConnsPerHost: 12,
	}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return &ChatGateway{endpoint: strings.TrimRight(base, "/") + "/v1/chat/completions", token: token, client: client, clock: c, slots: make(chan struct{}, 24)}, nil
}

func (g *ChatGateway) admit() bool {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.openUntil.IsZero() {
		return true
	}
	if g.clock.Now().Before(g.openUntil) {
		return false
	}
	g.failures = 0
	g.openUntil = time.Time{}
	return true
}

func (g *ChatGateway) observe(success bool) {
	g.mu.Lock()
	defer g.mu.Unlock()
	if success {
		g.failures = 0
		g.openUntil = time.Time{}
		return
	}
	g.failures++
	if g.failures >= 2 {
		g.openUntil = g.clock.Now().Add(30 * time.Second)
	}
}

func (g *ChatGateway) request(ctx context.Context, c apix.Call, r chatextras.GatewayRequest) (*http.Request, error) {
	body, err := json.Marshal(r.Body)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, g.endpoint, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+g.token)
	req.Header.Set("X-Omi-Service-Caller", "backend")
	req.Header.Set("X-Omi-User-Uid", c.Tenant())
	req.Header.Set("X-Omi-LLM-Feature", r.Feature)
	req.Header.Set("X-Omi-Request-Id", r.RequestID)
	if r.Platform != nil {
		platform := strings.ToLower(strings.TrimSpace(*r.Platform))
		switch platform {
		case "desktop", "mobile", "web":
			req.Header.Set("X-Omi-App-Platform", platform)
		}
	}
	return req, c.Err()
}

// Run charges only after a successful response (and valid JSON for a single reply).
func (g *ChatGateway) Run(ctx context.Context, c apix.Call, r chatextras.GatewayRequest, accepted func(apix.Call) error, receive func(apix.Call, []byte) error) (runErr error) {
	if !g.admit() {
		return chatextras.ErrCircuitOpen
	}
	select {
	case g.slots <- struct{}{}:
		defer func() { <-g.slots }()
	case <-ctx.Done():
		return ctx.Err()
	}
	req, err := g.request(ctx, c, r)
	if err != nil {
		return err
	}
	res, err := g.client.Do(req)
	if err != nil {
		if ctx.Err() == nil {
			g.observe(false)
		}
		return errGateway
	}
	defer func() {
		if e := res.Body.Close(); e != nil && runErr == nil {
			runErr = errGateway
		}
	}()
	if res.StatusCode >= 400 || !r.Streaming && res.StatusCode >= 300 {
		if res.StatusCode == http.StatusBadGateway || res.StatusCode == http.StatusGatewayTimeout {
			g.observe(false)
		}
		return errGateway
	}
	if r.Streaming {
		return g.stream(ctx, c, res.Body, accepted, receive)
	}
	return g.single(ctx, c, res.Body, accepted, receive)
}

func (g *ChatGateway) single(ctx context.Context, c apix.Call, body io.Reader, accepted func(apix.Call) error, receive func(apix.Call, []byte) error) error {
	const maxReply = 16 << 20
	raw, err := io.ReadAll(io.LimitReader(body, maxReply+1))
	if err != nil && ctx.Err() == nil {
		g.observe(false)
	}
	if err != nil || len(raw) > maxReply || !json.Valid(raw) {
		return errGateway
	}
	if err = accepted(c); err != nil {
		return err
	}
	g.observe(true)
	return receive(c, raw)
}

func (g *ChatGateway) stream(ctx context.Context, c apix.Call, body io.Reader, accepted func(apix.Call) error, receive func(apix.Call, []byte) error) error {
	if err := accepted(c); err != nil {
		return err
	}
	buf := make([]byte, 32<<10)
	for {
		n, err := body.Read(buf)
		if n > 0 {
			if e := receive(c, buf[:n]); e != nil {
				return e
			}
		}
		if errors.Is(err, io.EOF) {
			g.observe(true)
			return nil
		}
		if err != nil {
			if ctx.Err() == nil {
				g.observe(false)
			}
			return errGateway
		}
	}
}

type gatewayConn struct {
	net.Conn
	clock clock.Clock
}

func (c gatewayConn) Read(buf []byte) (int, error) {
	if err := c.SetReadDeadline(c.clock.Now().Add(20 * time.Second)); err != nil {
		return 0, err
	}
	return c.Conn.Read(buf)
}
