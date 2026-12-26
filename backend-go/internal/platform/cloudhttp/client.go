// Package cloudhttp bounds provider exchanges and keeps remote bodies out of errors.
package cloudhttp

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// Token returns a current OAuth access token.
type Token func(context.Context) (string, error)

// Config binds a trusted provider endpoint and a bounded request lifetime.
type Config struct {
	HTTP    *http.Client
	BaseURL string
	Timeout time.Duration
}

// Client never follows redirects with provider credentials.
type Client struct {
	http    http.Client
	base    string
	timeout time.Duration
}

// New restricts plaintext to loopback servers.
func New(c Config) (*Client, error) {
	u, err := url.Parse(c.BaseURL)
	if err != nil || u.Host == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || c.HTTP == nil || c.Timeout <= 0 {
		return nil, errors.New("cloudhttp: invalid configuration")
	}
	loopback := u.Scheme == "http" && (u.Hostname() == "127.0.0.1" || u.Hostname() == "::1")
	if u.Scheme != "https" && !loopback {
		return nil, errors.New("cloudhttp: insecure endpoint")
	}
	client := *c.HTTP
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return &Client{client, strings.TrimRight(c.BaseURL, "/"), c.Timeout}, nil
}

// StatusError exposes only the provider status.
type StatusError struct{ Code int }

func (e *StatusError) Error() string { return fmt.Sprintf("provider HTTP %d", e.Code) }

// Status reports whether err represents code.
func Status(err error, code int) bool {
	e, ok := errors.AsType[*StatusError](err)
	return ok && e.Code == code
}

// ErrLimit indicates a body exceeding the operation's cap.
var ErrLimit = errors.New("cloudhttp: body too large")

// Request contains a relative resource path and optional authentication.
type Request struct {
	Method, Path, ContentType, APIKey string
	Token                             Token
	Body                              []byte
	Limit                             int64
}

// Do returns bounded bytes even on a status error for provider-specific classification.
func (c *Client) Do(ctx context.Context, in Request) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, c.timeout)
	defer cancel()
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, in.Method, c.base+in.Path, bytes.NewReader(in.Body))
	if err != nil {
		return nil, err
	}
	if in.ContentType != "" {
		req.Header.Set("Content-Type", in.ContentType)
	}
	if in.APIKey != "" {
		req.Header.Set("Api-Key", in.APIKey)
	}
	if in.Token != nil {
		token, tokenErr := in.Token(ctx)
		if tokenErr != nil {
			return nil, tokenErr
		}
		if token == "" {
			return nil, errors.New("cloudhttp: empty access token")
		}
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return nil, err
	}

	data, err := io.ReadAll(io.LimitReader(resp.Body, min(in.Limit, math.MaxInt64-1)+1))
	// A close failure after EOF cannot make a completed POST safe to repeat.
	if closeErr := resp.Body.Close(); err != nil {
		return nil, errors.Join(err, closeErr)
	}
	if int64(len(data)) > in.Limit {
		return nil, ErrLimit
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return data, &StatusError{resp.StatusCode}
	}
	return data, nil
}

// JSON posts a bounded JSON document.
func (c *Client) JSON(ctx context.Context, in Request, payload any, maxBytes int) ([]byte, error) {
	data, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	if len(data) > maxBytes {
		return nil, ErrLimit
	}
	in.Method = http.MethodPost
	in.ContentType = "application/json"
	in.Body = data
	return c.Do(ctx, in)
}
