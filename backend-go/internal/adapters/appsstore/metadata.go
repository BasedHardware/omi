package appsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const (
	authorizationPath = "/.well-known/oauth-authorization-server"
	resourcePath      = "/.well-known/oauth-protected-resource"
	initialize        = `{"jsonrpc":"2.0","method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"Omi","version":"1.0.0"}},"id":1}`
)

var resourceParam = regexp.MustCompile(`(?i)(?:^|[\s,])resource_metadata\s*=\s*(?:"([^"]+)"|([^\s,]+))`)

// MetadataClient uses the same public-address checks for discovery and every redirect.
type MetadataClient struct{ Transport http.RoundTripper }

// Discovery consumes two different document types. Only the first issuer
// matters, and unrelated fields must not invalidate otherwise usable endpoints.
type metadata map[string]any

func (m metadata) authorization() appscatalog.Discovery {
	endpoint := storedString(m["authorization_endpoint"])
	if endpoint == "" || storedString(m["token_endpoint"]) == "" {
		return appscatalog.Discovery{}
	}
	result := appscatalog.Discovery{Endpoint: endpoint}
	switch scopes := m["scopes_supported"].(type) {
	case []any:
		for _, value := range scopes {
			scope, ok := value.(string)
			if !ok {
				return appscatalog.Discovery{Endpoint: endpoint}
			}
			result.Scopes = append(result.Scopes, scope)
		}
	case string:
		// Python's " ".join iterates a string by code point.
		result.Scopes = strings.Split(scopes, "")
	}
	return result
}

func (m MetadataClient) request(ctx context.Context, method, target string) (*http.Response, error) {
	var body io.Reader
	if method == http.MethodPost {
		body = strings.NewReader(initialize)
	}
	req, err := http.NewRequestWithContext(ctx, method, target, body)
	if err != nil {
		return nil, err
	}
	if method == http.MethodPost {
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Accept", "application/json, text/event-stream")
	}
	return m.Transport.RoundTrip(req)
}

func (m MetadataClient) read(ctx context.Context, target string) metadata {
	for range 4 {
		resp, err := m.request(ctx, http.MethodGet, target)
		if err != nil {
			return metadata{}
		}
		var data metadata
		if resp.StatusCode == http.StatusOK {
			var body []byte
			body, err = io.ReadAll(io.LimitReader(resp.Body, (1<<20)+1))
			if err == nil && len(body) <= 1<<20 {
				err = json.Unmarshal(bytes.TrimPrefix(body, []byte("\xef\xbb\xbf")), &data)
			}
		}
		if closeErr := resp.Body.Close(); closeErr != nil || err != nil {
			return metadata{}
		}
		if resp.StatusCode < 300 || resp.StatusCode >= 400 {
			return data
		}
		next, locationErr := resp.Location()
		if locationErr != nil {
			return metadata{}
		}
		target = next.String()
	}
	return metadata{}
}

func (m MetadataClient) resources(ctx context.Context, server *url.URL) []string {
	resp, err := m.request(ctx, http.MethodPost, server.String())
	if err != nil {
		return nil
	}
	if err = resp.Body.Close(); err != nil {
		return nil
	}
	if resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden {
		if fields := resourceParam.FindStringSubmatch(strings.Join(resp.Header.Values("WWW-Authenticate"), ", ")); fields != nil {
			return []string{fields[1] + fields[2]}
		}
	}
	base := server.Scheme + "://" + server.Host + resourcePath
	return slices.Compact([]string{base + strings.TrimRight(server.EscapedPath(), "/"), base})
}

func (m MetadataClient) resolve(ctx context.Context, server *url.URL) appscatalog.Discovery {
	for _, target := range m.resources(ctx, server) {
		issuers, ok := m.read(ctx, target)["authorization_servers"].([]any)
		if !ok || len(issuers) == 0 {
			continue
		}
		issuer, err := url.Parse(storedString(issuers[0]))
		if err != nil || issuer.Host == "" {
			continue
		}
		base := issuer.Scheme + "://" + issuer.Host
		path := strings.TrimRight(issuer.EscapedPath(), "/")
		for _, endpoint := range slices.Compact([]string{base + authorizationPath + path, base + path + authorizationPath}) {
			if meta := m.read(ctx, endpoint).authorization(); meta.Endpoint != "" {
				return meta
			}
		}
	}
	return appscatalog.Discovery{}
}

// Discover tries the origin first and falls back to RFC 9728 protected-resource metadata.
func (m MetadataClient) Discover(ctx context.Context, c apix.Call, target string) appscatalog.Discovery {
	server, err := url.Parse(target)
	if err != nil || server.Host == "" || c.Err() != nil {
		return appscatalog.Discovery{}
	}
	ctx, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	if meta := m.read(ctx, server.Scheme+"://"+server.Host+authorizationPath).authorization(); meta.Endpoint != "" {
		return meta
	}
	return m.resolve(ctx, server)
}

// Consent builds the ordered query expected by the Python client.
func (MetadataClient) Consent(reg appscatalog.Registration, meta appscatalog.Discovery, state, challenge string) string {
	params := []safehttp.QueryParam{{Name: "response_type", Value: "code"}, {Name: "client_id", Value: reg.Client}, {Name: "redirect_uri", Value: reg.Redirect}, {Name: "state", Value: state}}
	if len(meta.Scopes) > 0 {
		params = append(params, safehttp.QueryParam{Name: "scope", Value: strings.Join(meta.Scopes, " ")})
	}
	params = append(params, safehttp.QueryParam{Name: "code_challenge", Value: challenge}, safehttp.QueryParam{Name: "code_challenge_method", Value: "S256"})
	return meta.Endpoint + "?" + safehttp.AppendQueryParams("", params...)
}
