package main

import (
	"errors"
	"log/slog"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"slices"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The direct Cloud Run origin from backend/deploy/runtime_env.yaml. A public
// API host would re-enter the weighted rule, and a caller-selected URL would
// expose the caller's credentials. Never resolve a target from request headers.
const integrationHost = "backend-integration-hhibjajaja-uc.a.run.app"

func configureMCPProxy(cfg *apix.Config, opt options, registry prometheus.Registerer, transport http.RoundTripper) error {
	if opt.mode != ModeRoutes || !slices.Contains(opt.names, "mcp-hosted") {
		return nil
	}
	if os.Getenv("APID_MCP_FALLBACK_ORIGIN") != "https://"+integrationHost {
		return errors.New("hosted MCP requires the pinned direct backend-integration origin")
	}
	vector := slices.Contains([]string{"1", "true", "yes", "on"}, strings.ToLower(strings.TrimSpace(os.Getenv("OMI_PINECONE_ENABLED"))))
	// On unless explicitly off. Off serves both searches from Go, newest first.
	searchForward := !slices.Contains([]string{"0", "false", "off", "no"}, strings.ToLower(strings.TrimSpace(os.Getenv("OMI_GO_MCP_SEARCH_FORWARD"))))
	classify, err := mcpoauth.HostedRouter(vector, searchForward)
	if err != nil {
		return err
	}
	decisions := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_apid_mcp_post_dispatch_total",
		Help: "Hosted MCP POST routing decisions before admission, one per request. Batches use the first fallback reason.",
	}, []string{"destination", "tool", "reason"})
	if err = registry.Register(decisions); err != nil {
		return err
	}
	upstream := integrationProxy(transport)
	cfg.MCPFallback = func(body []byte) http.Handler {
		d := classify(body)
		if d.Forward {
			decisions.WithLabelValues("fallback", d.Tool, d.Reason).Inc()
			return upstream
		}
		decisions.WithLabelValues("native", d.Tool, d.Reason).Inc()
		return nil
	}
	return nil
}

func singleUseTransport() *http.Transport {
	// Each fallback can perform a write. Use one fresh HTTP/1 connection and
	// a non-replayable body, even if the caller supplied an idempotency key.
	protocols := new(http.Protocols)
	protocols.SetHTTP1(true)
	return &http.Transport{Protocols: protocols, DisableKeepAlives: true, DisableCompression: true, TLSHandshakeTimeout: 5 * time.Second, MaxResponseHeaderBytes: 64 << 10}
}

func integrationProxy(transport http.RoundTripper) http.Handler {
	upstream := pinnedProxy(transport, integrationHost)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || (r.URL.Path != "/v1/mcp" && r.URL.Path != "/v1/mcp/sse") || unsafeMCPHeaders(r.Header) {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		upstream.ServeHTTP(w, r)
	})
}

func pinnedProxy(transport http.RoundTripper, host string) http.Handler {
	proxy := &httputil.ReverseProxy{
		Transport: transport,
		Rewrite: func(p *httputil.ProxyRequest) {
			// ReverseProxy has stripped hop-by-hop, Connection-nominated and
			// forwarded headers. Keep the original query, including empty values.
			p.Out.URL = &url.URL{Scheme: "https", Host: host, Path: p.In.URL.Path, RawQuery: p.In.URL.RawQuery, ForceQuery: p.In.URL.ForceQuery}
			p.Out.Host = host
			p.Out.GetBody = nil
			p.Out.Trailer = nil
			p.Out.Header.Del("X-Serverless-Authorization")
			p.Out.Header.Del("Te")
		},
		ErrorLog: slog.NewLogLogger(slog.DiscardHandler, slog.LevelError),
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, _ error) {
			status := http.StatusBadGateway
			if r.Context().Err() != nil {
				status = http.StatusGatewayTimeout
			}
			w.WriteHeader(status)
		},
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// Keep apix CORS on local errors. Only replace it once an upstream
		// response is accepted. The callback closes over this request's writer.
		forward := *proxy
		forward.ModifyResponse = func(resp *http.Response) error {
			if resp.StatusCode == http.StatusSwitchingProtocols || resp.StatusCode >= 300 && resp.StatusCode < 400 {
				return errors.New("unexpected upstream redirect or upgrade")
			}
			for key := range w.Header() {
				if strings.HasPrefix(key, "Access-Control-") {
					w.Header().Del(key)
				}
			}
			return nil
		}
		forward.ServeHTTP(w, r)
	})
}

func unsafeMCPHeaders(h http.Header) bool {
	if len(h.Values("Authorization")) > 1 || h.Get("Upgrade") != "" {
		return true
	}
	// A hop-by-hop declaration must never silently remove authentication,
	// protocol constraints, or the representation of a mutation.
	for _, line := range h.Values("Connection") {
		for token := range strings.SplitSeq(line, ",") {
			key := strings.ToLower(strings.TrimSpace(token))
			if key == "authorization" || key == "idempotency-key" || strings.HasPrefix(key, "mcp-") || strings.HasPrefix(key, "content-") {
				return true
			}
		}
	}
	return false
}
