// Package oauthproviders is the sign-in unit's side of Google, Apple and Firebase
// Authentication: the two provider token exchanges, the Firebase sign-in that names the
// account, the display-name update, the custom-token signer and the local emulator.
//
// Every failure is one of the unit's typed errors. Nothing from a remote body, no URL and no
// token reaches an error, because the sign-in URL carries the Firebase API key.
package oauthproviders

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const (
	// The bounds of Python's auth client (backend/utils/http_client.py:596-615).
	callTimeout    = 10 * time.Second
	connectTimeout = 2 * time.Second
	responseLimit  = 64 << 10

	defaultGoogleExchange = "https://oauth2.googleapis.com/token"
	defaultAppleExchange  = "https://appleid.apple.com/auth/token"
	defaultIdentity       = "https://identitytoolkit.googleapis.com"

	formType = "application/x-www-form-urlencoded"
	jsonType = "application/json"
)

// DialFunc connects to a provider.
type DialFunc func(ctx context.Context, network, addr string) (net.Conn, error)

// Endpoints are the three remote origins. The zero value is the real ones; a test or the
// parity kit points them at a loopback stub.
type Endpoints struct {
	GoogleToken string
	AppleToken  string
	// Identity is the Identity Toolkit origin, without a path.
	Identity string
}

// Google is the Google OAuth client. An empty field means Google is not configured.
type Google struct {
	ClientID     string
	ClientSecret string
}

// Apple is the Sign in with Apple service. An empty field means Apple is not configured.
type Apple struct {
	ClientID string
	TeamID   string
	KeyID    string
	// PrivateKeyPEM is the P-256 key Apple issued, in PEM.
	PrivateKeyPEM string
}

// Config is everything the client needs. Secrets stay in this value: they are sent or used
// to sign, never compared, logged or returned.
type Config struct {
	Google Google
	Apple  Apple
	// BaseURL is this API's public origin, which the provider callbacks are under.
	BaseURL string
	// FirebaseAPIKey authorizes accounts:signInWithIdp.
	FirebaseAPIKey string
	// ProjectID and Bearer authorize the display-name update. Without them it is not
	// configured, and sign-in still succeeds.
	ProjectID string
	Bearer    func(ctx context.Context) (string, error)
	Endpoints Endpoints
	// Dial is nil in production: connections then go only to public addresses. A test passes
	// a plain dialer to reach its loopback stub.
	Dial  DialFunc
	Clock clock.Clock
}

// Client implements authsession.Providers and authsession.Identity.
type Client struct {
	cfg  Config
	http *http.Client
}

// New returns a client. It does not connect.
func New(cfg Config) (*Client, error) {
	if cfg.Clock == nil {
		return nil, errors.New("oauthproviders: a clock is required")
	}
	if cfg.Endpoints.GoogleToken == "" {
		cfg.Endpoints.GoogleToken = defaultGoogleExchange
	}
	if cfg.Endpoints.AppleToken == "" {
		cfg.Endpoints.AppleToken = defaultAppleExchange
	}
	if cfg.Endpoints.Identity == "" {
		cfg.Endpoints.Identity = defaultIdentity
	}
	for _, endpoint := range []string{cfg.Endpoints.GoogleToken, cfg.Endpoints.AppleToken, cfg.Endpoints.Identity} {
		u, err := url.Parse(endpoint)
		if err != nil || u.Host == "" || (u.Scheme != "https" && u.Scheme != "http") || u.User != nil || u.RawQuery != "" {
			return nil, errors.New("oauthproviders: an endpoint must be an http(s) URL without credentials or query")
		}
	}
	return &Client{cfg: cfg, http: newHTTPClient(cfg.Dial)}, nil
}

// newHTTPClient builds the one client for all three hosts. Keep-alive is off, as in Python:
// a POST cannot be replayed, so a stale pooled socket would fail a sign-in.
func newHTTPClient(dial DialFunc) *http.Client {
	if dial == nil {
		dial = safehttp.PublicDial(net.DefaultResolver, &net.Dialer{Timeout: connectTimeout})
	}
	return &http.Client{
		Timeout: callTimeout,
		Transport: &http.Transport{
			Proxy:                 nil,
			DialContext:           dial,
			DisableKeepAlives:     true,
			TLSHandshakeTimeout:   connectTimeout,
			ResponseHeaderTimeout: callTimeout,
		},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

// Close releases the client's connections.
func (c *Client) Close() { c.http.CloseIdleConnections() }

// call is one POST.
type call struct {
	url         string
	contentType string
	body        []byte
	bearer      string
}

// post sends one request and decodes a 200 JSON answer into out. A non-200 is
// authsession.ErrRefused; no answer, a cut answer or an answer that is not the expected JSON
// is authsession.ErrUnreachable. The transport error is dropped on purpose: it quotes the
// URL, and the sign-in URL holds the API key.
func post(ctx context.Context, live apix.Call, client *http.Client, in call, out any) error {
	if err := live.Err(); err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, in.url, bytes.NewReader(in.body))
	if err != nil {
		return authsession.ErrNotConfigured
	}
	req.Header.Set("Content-Type", in.contentType)
	if in.bearer != "" {
		req.Header.Set("Authorization", "Bearer "+in.bearer)
	}
	resp, err := client.Do(req)
	if err != nil {
		if ctxErr := ctx.Err(); ctxErr != nil {
			return ctxErr
		}
		return authsession.ErrUnreachable
	}
	data, readErr := io.ReadAll(io.LimitReader(resp.Body, responseLimit+1))
	if closeErr := resp.Body.Close(); closeErr != nil || readErr != nil || len(data) > responseLimit {
		return authsession.ErrUnreachable
	}
	if resp.StatusCode != http.StatusOK {
		return authsession.ErrRefused
	}
	if out == nil {
		return nil
	}
	if err := json.Unmarshal(data, out); err != nil {
		return authsession.ErrUnreachable
	}
	return nil
}

// formBody is a urlencoded body with its fields in the order given, encoded as Python's
// urlencode does, so the bytes sent are the bytes Python sends.
func formBody(pairs ...[2]string) []byte {
	var b bytes.Buffer
	for i, kv := range pairs {
		if i > 0 {
			b.WriteByte('&')
		}
		b.WriteString(rules.QuotePlus(kv[0]))
		b.WriteByte('=')
		b.WriteString(rules.QuotePlus(kv[1]))
	}
	return b.Bytes()
}

// jsonBody is compact JSON without HTML escaping, as Python's client sends it.
func jsonBody(v any) ([]byte, error) {
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(b.Bytes(), []byte("\n")), nil
}
