// Package pushdapps forwards realtime integration work to the authenticated
// backend-sync owner. Python keeps ownership of accepted app and notification effects.
package pushdapps

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"

	"golang.org/x/oauth2"
	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

const endpointPath = "/internal/pushd/realtime-integrations"

// Python wraps a transcript frame with request identity fields. The route allows
// the 4 MiB pushd frame plus a bounded envelope for those fields.
const maxRequestBodyBytes = (4 << 20) + 4096

// Config is the backend-sync endpoint and the exact OIDC audience it accepts.
type Config struct {
	URL      string
	Audience string
	Timeout  time.Duration
}

// Client forwards one transcript dispatch to Python's accepted-work owner.
type Client struct {
	url    string
	tokens oauth2.TokenSource
	http   *http.Client
}

type request struct {
	RequestID      string            `json:"request_id"`
	UID            string            `json:"uid"`
	ClientKind     string            `json:"client_kind"`
	ConversationID string            `json:"conversation_id,omitempty"`
	Segments       []json.RawMessage `json:"segments"`
}

type response struct {
	Outcome string `json:"outcome"`
}

// New validates configuration and mints a dedicated OIDC token for the backend-sync route.
func New(ctx context.Context, cfg Config) (*Client, error) {
	endpoint, tokens, timeout, transport, err := open(ctx, cfg, endpointPath)
	if err != nil {
		return nil, err
	}
	return newWithTransport(endpoint, tokens, timeout, transport), nil
}

// open validates that cfg.URL is the HTTPS backend-sync route at path and builds the
// OIDC token source and SSRF-safe transport both clients use.
func open(ctx context.Context, cfg Config, path string) (string, oauth2.TokenSource, time.Duration, http.RoundTripper, error) {
	if strings.TrimSpace(cfg.Audience) == "" {
		return "", nil, 0, nil, errors.New("pushd app integrations: OIDC audience is required")
	}
	u, err := url.Parse(strings.TrimSpace(cfg.URL))
	if err != nil || u.Scheme != "https" || u.Host == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || u.Path != path {
		return "", nil, 0, nil, errors.New("pushd app integrations: URL must be the HTTPS backend-sync route")
	}
	if cfg.Timeout <= 0 {
		cfg.Timeout = 60 * time.Second
	}
	tokens, err := idtoken.NewTokenSource(ctx, cfg.Audience)
	if err != nil {
		return "", nil, 0, nil, errors.New("pushd app integrations: OIDC token source unavailable")
	}
	transport := &http.Transport{
		DialContext:       safehttp.PublicDial(&net.Resolver{}, &net.Dialer{Timeout: 2 * time.Second}),
		ForceAttemptHTTP2: true,
		MaxIdleConns:      24,
		IdleConnTimeout:   30 * time.Second,
	}
	return u.String(), tokens, cfg.Timeout, transport, nil
}

func newWithTransport(endpoint string, tokens oauth2.TokenSource, timeout time.Duration, transport http.RoundTripper) *Client {
	return &Client{url: endpoint, tokens: tokens, http: noRedirectClient(timeout, transport)}
}

func noRedirectClient(timeout time.Duration, transport http.RoundTripper) *http.Client {
	return &http.Client{
		Transport:     transport,
		Timeout:       timeout,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

// Close releases idle backend-sync connections.
func (c *Client) Close() { c.http.CloseIdleConnections() }

// Transcript delegates app integration dispatch. It has no retry or Go-side fallback:
// a timeout leaves the outcome unknown, and Python's owner token fences any late work.
func (c *Client) Transcript(ctx context.Context, uid, clientKind string, item pushd.TranscriptItem) (err error) {
	if strings.TrimSpace(uid) == "" || len(uid) > 128 {
		return errors.New("pushd app integrations: invalid uid")
	}
	requestID := item.RequestID
	if requestID == "" {
		return errors.New("pushd app integrations: stable request ID is required")
	}
	// RealtimeIntegrationsRequest limits only the app delivery, not the socket or webhook.
	if len(item.Segments) > 256 {
		return errors.New("pushd app integrations: too many transcript segments")
	}
	segments := item.Segments
	if segments == nil {
		segments = []json.RawMessage{}
	}
	token, err := c.tokens.Token()
	if err != nil {
		return errors.New("pushd app integrations: OIDC token unavailable")
	}
	body, err := json.Marshal(request{
		RequestID: requestID, UID: uid, ClientKind: clientKind,
		ConversationID: item.MemoryID, Segments: segments,
	})
	if err != nil {
		return errors.New("pushd app integrations: request encoding failed")
	}
	if len(body) > maxRequestBodyBytes {
		return errors.New("pushd app integrations: transcript exceeds the backend-sync request limit")
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.url, bytes.NewReader(body))
	if err != nil {
		return errors.New("pushd app integrations: request construction failed")
	}
	req.Header.Set("Authorization", "Bearer "+token.AccessToken)
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.http.Do(req)
	if err != nil {
		return fmt.Errorf("pushd app integrations: backend-sync request failed: %T", err)
	}
	defer func() {
		if closeErr := resp.Body.Close(); closeErr != nil && err == nil {
			err = errors.New("pushd app integrations: response body close failed")
		}
	}()
	if resp.StatusCode != http.StatusAccepted {
		return fmt.Errorf("pushd app integrations: backend-sync refused request with status %d", resp.StatusCode)
	}
	var result response
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1025)).Decode(&result); err != nil {
		return errors.New("pushd app integrations: invalid backend-sync response")
	}
	if result.Outcome != "accepted" && result.Outcome != "duplicate" {
		return errors.New("pushd app integrations: unexpected backend-sync outcome")
	}
	return nil
}
