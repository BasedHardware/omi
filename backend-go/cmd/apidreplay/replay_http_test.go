package apidreplay

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

func request(t *testing.T, c parityCase) *http.Request {
	t.Helper()
	var body io.Reader
	switch {
	case c.When.Text != nil:
		body = strings.NewReader(*c.When.Text)
	case c.When.JSON != nil:
		body = bytes.NewReader(c.When.JSON)
	}
	q := url.Values{}
	for _, pair := range c.When.Query {
		q.Add(pair[0], pair[1])
	}
	target := c.When.Path
	if len(q) > 0 {
		target += "?" + q.Encode()
	}
	req := httptest.NewRequestWithContext(t.Context(), c.When.Method, target, body)
	if c.When.JSON != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	for _, h := range c.When.Headers {
		req.Header.Set(h[0], h[1])
	}
	return req
}

// speechBody is the digest that recorded speech carries instead of its bytes.
func speechBody(got *httptest.ResponseRecorder, want any) any {
	if _, digest := want.(string); digest && got.Header().Get("Content-Type") == "audio/mpeg" {
		return hashHex(got.Body.String())
	}
	return responseBody(got)
}

func responseBody(got *httptest.ResponseRecorder) any {
	if got.Body.Len() == 0 {
		return nil
	}
	if strings.Contains(got.Header().Get("Content-Type"), "json") {
		var v any
		if json.Unmarshal(got.Body.Bytes(), &v) == nil {
			return v
		}
	}
	switch got.Header().Get("Content-Type") {
	case "audio/wav", "audio/mpeg", "application/octet-stream":
		return map[string]any{"$base64": base64.StdEncoding.EncodeToString(got.Body.Bytes())}
	}
	return map[string]any{"$text": got.Body.String()}
}
