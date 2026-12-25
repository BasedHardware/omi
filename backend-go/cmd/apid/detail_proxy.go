package main

import (
	"net/http"
	"net/url"
	"slices"
	"strings"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// backend's direct Cloud Run URL is disabled. D1's dedicated guard selects
// Python on this host. Never send emulator or development credentials there.
func configureDetailProxy(cfg *apix.Config, opt options, primary docstore.Config, registry prometheus.Registerer, transport http.RoundTripper) error {
	if opt.mode != ModeRoutes || !slices.Contains(opt.names, "conversations") ||
		primary.Project != "based-hardware" || primary.Database != "omi-uc1" || primary.Emulator != "" {
		return nil
	}
	attempts := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_apid_conversation_detail_fallback_total",
		Help: "Admitted plain detail reads handed to Python for a write only it makes: first-open enrichment or a paid-lock heal.",
	}, []string{"reason"})
	if err := registry.Register(attempts); err != nil {
		return err
	}
	upstream := pinnedProxy(transport, "api.omi.me")
	cfg.DetailFallback = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !safeDetailRequest(r) {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		req := r.Clone(r.Context())
		req.Body, req.GetBody, req.Trailer, req.TransferEncoding = http.NoBody, nil, nil, nil
		req.Header.Set(conversations.DetailFallbackHeader, "1")
		attempts.WithLabelValues(apix.ForwardReason(r.Context())).Inc()
		upstream.ServeHTTP(w, req)
	})
	return nil
}

// Reject ambiguous hops instead of letting ReverseProxy remove a credential,
// the loop marker or a header that changes the incumbent's write behavior.
func safeDetailRequest(r *http.Request) bool {
	id, found := strings.CutPrefix(r.URL.Path, "/v1/conversations/")
	if !found || id == "" || id == "." || id == ".." || strings.ContainsAny(id, "/\\") ||
		r.Method != http.MethodGet || !safeDetailQuery(r.URL.RawQuery) || r.ContentLength != 0 || len(r.TransferEncoding) != 0 {
		return false
	}
	h := r.Header
	if len(h.Values("Authorization")) != 1 || len(h.Values(conversations.DetailFallbackHeader)) != 0 ||
		len(h.Values("Upgrade")) != 0 || len(h.Values("X-Omi-Recording-Detail")) > 1 || h.Get("X-Omi-Recording-Detail") == "1" {
		return false
	}
	for _, value := range h.Values("Connection") {
		if !strings.EqualFold(value, "keep-alive") && !strings.EqualFold(value, "close") {
			return false
		}
	}
	return true
}

// safeDetailQuery admits the query strings the detail route hands off: none, or only the
// forwardable parameters, each once. The query goes upstream unchanged.
func safeDetailQuery(raw string) bool {
	if raw == "" {
		return true
	}
	values, err := url.ParseQuery(raw)
	if err != nil {
		return false
	}
	for name, v := range values {
		if !conversations.ForwardableQuery(name) || len(v) != 1 {
			return false
		}
	}
	return true
}
