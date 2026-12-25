// Package gatewayproviders calls OpenAI-compatible model providers for the LLM gateway:
// one HTTP request per attempt, the failure classified into the gateway's closed classes.
// Nothing a provider says in an error body leaves this package.
package gatewayproviders

import (
	"bytes"
	"context"
	"errors"
	"io"
	"math"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	// errorPreviewBytes bounds how much of an error body is read to classify it.
	errorPreviewBytes = 1000
	// DefaultMaxResponseBytes bounds a success body, as Python's default does.
	DefaultMaxResponseBytes = 2 << 20
)

// Endpoint is one provider's OpenAI-compatible API.
type Endpoint struct {
	// BaseURL includes the API version and ends before /chat/completions.
	BaseURL string
	// APIKey is the deployment's own key; empty means company-paid calls are refused.
	APIKey string
	// Headers are sent on every request to this provider.
	Headers map[string]string
}

// Config lists the wired providers by name.
type Config struct {
	Endpoints        map[string]Endpoint
	MaxResponseBytes int64
	// OnCloseError counts cleanup failures without exposing provider text.
	OnCloseError func()
}

// Client implements the gateway's Providers port.
type Client struct {
	http         *http.Client
	endpoints    map[string]Endpoint
	maxBytes     int64
	onCloseError func()
}

var _ gateway.Providers = (*Client)(nil)

// New builds the client. The binary supplies the HTTP client, so the dial policy (public
// addresses only in production) is decided there. Redirects are never followed: a provider
// that redirects would receive the key at an address nobody configured.
func New(cfg Config, client *http.Client) (*Client, error) {
	if client == nil {
		return nil, errors.New("gatewayproviders: an HTTP client is required")
	}
	endpoints := make(map[string]Endpoint, len(cfg.Endpoints))
	for name, endpoint := range cfg.Endpoints {
		base, err := url.Parse(endpoint.BaseURL)
		if err != nil || base.Hostname() == "" || (base.Scheme != "http" && base.Scheme != "https") || base.User != nil ||
			base.RawQuery != "" || base.Fragment != "" {
			return nil, errors.New("gatewayproviders: invalid base URL for provider " + name)
		}
		endpoint.BaseURL = strings.TrimRight(base.String(), "/")
		endpoints[name] = endpoint
	}
	maxBytes := cfg.MaxResponseBytes
	if maxBytes < 0 || maxBytes == math.MaxInt64 {
		return nil, errors.New("gatewayproviders: invalid response byte limit")
	}
	if maxBytes == 0 {
		maxBytes = DefaultMaxResponseBytes
	}
	bounded := *client
	bounded.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return &Client{http: &bounded, endpoints: endpoints, maxBytes: maxBytes, onCloseError: cfg.OnCloseError}, nil
}

// Known reports whether a provider is wired.
func (c *Client) Known(provider string) bool {
	_, ok := c.endpoints[provider]
	return ok
}

// Chat sends one chat completion request.
func (c *Client) Chat(ctx context.Context, call apix.Call, step gateway.Step, cred gateway.Credentials, timeout time.Duration) (rules.Value, *rules.ProviderFault) {
	return c.post(ctx, call, "/chat/completions", step, cred, timeout)
}

// Embed sends one embeddings request.
func (c *Client) Embed(ctx context.Context, call apix.Call, step gateway.Step, cred gateway.Credentials, timeout time.Duration) (rules.Value, *rules.ProviderFault) {
	return c.post(ctx, call, "/embeddings", step, cred, timeout)
}

func (c *Client) post(ctx context.Context, call apix.Call, path string, step gateway.Step, cred gateway.Credentials, timeout time.Duration) (rules.Value, *rules.ProviderFault) {
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	response, fault := c.dispatch(ctx, call, path, step, cred)
	if fault != nil {
		return rules.Value{}, fault
	}
	byok := cred.Mode == gateway.BYOK
	// A fully read completion may already be billed. Cleanup must never
	// convert it into a retryable provider failure.
	defer func() {
		if err := response.Body.Close(); err != nil && c.onCloseError != nil {
			c.onCloseError()
		}
	}()
	return c.readResponse(ctx, response, byok)
}

func (c *Client) readResponse(ctx context.Context, response *http.Response, byok bool) (rules.Value, *rules.ProviderFault) {
	if response.StatusCode >= 400 {
		// Only a bounded preview is read, so a huge error body can not change the class
		// its status already decided.
		preview, readErr := io.ReadAll(io.LimitReader(response.Body, errorPreviewBytes))
		if readErr != nil {
			preview = nil
		}
		fault := rules.ClassifyStatus(response.StatusCode, preview, byok, response.Header.Get("Retry-After"))
		// A truncated or unreadable error cannot establish that Flex was unbilled.
		if response.StatusCode == http.StatusTooManyRequests {
			parsed, parseErr := rules.ParseJSON(preview)
			usage, found := parsed.Get("usage")
			fault.UsageReported = readErr != nil || parseErr != nil || parsed.Kind != rules.KindObject || (found && usage.Kind != rules.KindNull)
		}
		return rules.Value{}, &fault
	}
	if response.StatusCode < 200 || response.StatusCode > 299 {
		// A redirect or an informational answer is not a result.
		return rules.Value{}, &rules.ProviderFault{Class: rules.Provider5xxOmiPaid, UpstreamStatus: response.StatusCode}
	}
	body, err := io.ReadAll(io.LimitReader(response.Body, c.maxBytes+1))
	if err != nil {
		return rules.Value{}, transportFault(ctx, err)
	}
	if int64(len(body)) > c.maxBytes {
		return rules.Value{}, &rules.ProviderFault{Class: rules.Provider5xxOmiPaid, UpstreamStatus: response.StatusCode}
	}
	parsed, err := rules.ParseJSON(body)
	if err != nil || parsed.Kind != rules.KindObject {
		return rules.Value{}, &rules.ProviderFault{Class: rules.Provider5xxOmiPaid, UpstreamStatus: response.StatusCode}
	}
	return parsed, nil
}

// apiKey picks the key for a call: the caller's forwarded key for a BYOK request, the
// deployment's otherwise. The two are never mixed.
func apiKey(endpoint Endpoint, provider string, cred gateway.Credentials) (string, *rules.ProviderFault) {
	if cred.Mode == gateway.BYOK {
		key, ok := cred.Key(provider)
		if !ok {
			return "", &rules.ProviderFault{Class: rules.MissingBYOKKey}
		}
		return key, nil
	}
	if endpoint.APIKey == "" {
		return "", &rules.ProviderFault{Class: rules.InvalidConfig}
	}
	return endpoint.APIKey, nil
}

// transportFault classifies a request that got no usable response: the attempt's deadline,
// or anything else on the wire.
func transportFault(ctx context.Context, err error) *rules.ProviderFault {
	// A dial, TLS or HTTP-client timeout may precede the attempt deadline.
	var timeout interface{ Timeout() bool }
	if errors.Is(context.Cause(ctx), context.DeadlineExceeded) || (errors.As(err, &timeout) && timeout.Timeout()) {
		return &rules.ProviderFault{Class: rules.TimeoutBeforeOutput}
	}
	return &rules.ProviderFault{Class: rules.Provider5xxOmiPaid}
}

func (c *Client) dispatch(ctx context.Context, call apix.Call, path string, step gateway.Step, cred gateway.Credentials) (*http.Response, *rules.ProviderFault) {
	endpoint, ok := c.endpoints[step.Ref.Provider]
	if !ok {
		return nil, &rules.ProviderFault{Class: rules.InvalidConfig}
	}

	key, fault := apiKey(endpoint, step.Ref.Provider, cred)
	if fault != nil {
		return nil, fault
	}
	payload, err := rules.Encode(step.Request, rules.Format{})
	if err != nil || call.Err() != nil {
		return nil, &rules.ProviderFault{Class: rules.InvalidConfig}
	}

	request, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint.BaseURL+path, bytes.NewReader(payload))
	if err != nil {
		return nil, &rules.ProviderFault{Class: rules.InvalidConfig}
	}
	request.Header.Set("Authorization", "Bearer "+key)
	request.Header.Set("Content-Type", "application/json")
	for name, value := range endpoint.Headers {
		request.Header.Set(name, value)
	}
	response, err := c.http.Do(request)
	if err != nil {
		return nil, transportFault(ctx, err)
	}
	return response, nil
}
