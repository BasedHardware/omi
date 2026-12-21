package main

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"testing"

	"github.com/gorilla/websocket"
)

const batchPath = "/v4/listen?codec=pcm16&sample_rate=16000&language=en&source=phone&client_conversation_id=123e4567-e89b-12d3-a456-426614174000"

func TestDirectPercent(t *testing.T) {
	t.Setenv("LISTEND_UPSTREAM", "ws://localhost")
	t.Setenv("LISTEND_EDGE_PERCENT", "")
	for _, raw := range []string{"", "0", "0.5", "100", "-1", "101", "NaN", "+Inf", "bad"} {
		t.Setenv("LISTEND_DIRECT_PERCENT", raw)
		cfg, err := readConfig()
		want, valid := map[string]float64{"": 0, "0": 0, "0.5": 0.5, "100": 100}[raw]
		if (err == nil) != valid || cfg.directPercent != want {
			t.Errorf("percent %q: %v, %v", raw, cfg.directPercent, err)
		}
	}
}

func TestDirectProxyWithoutProductionAdapters(t *testing.T) {
	for _, percent := range []float64{0, 100} {
		backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.RequestURI() != batchPath || r.Header.Get("Authorization") != "Bearer token" {
				t.Error("proxy changed handshake")
			}
			c, err := upgrade(w, r, "")
			if err != nil {
				t.Error(err)
				return
			}
			defer closeQuietly(c)
			if err := c.WriteMessage(websocket.TextMessage, []byte("upstream")); err != nil {
				t.Error(err)
			}
		}))
		target, err := url.Parse(wsURL(backend.URL))
		if err != nil {
			t.Fatal(err)
		}
		s, _, err := newServer(config{upstream: *target, directPercent: percent}, nil)
		if err != nil {
			t.Fatal(err)
		}
		if s.prepareBatch != nil {
			t.Fatal("production authority installed without configuration")
		}
		server := httptest.NewServer(http.HandlerFunc(s.listen))
		c := dialRelay(t, server.URL+batchPath, http.Header{"Authorization": {"Bearer token"}})
		_, msg, err := c.ReadMessage()
		if err != nil || string(msg) != "upstream" {
			t.Fatalf("percent %v: %q, %v", percent, msg, err)
		}
		closeQuietly(c)
		server.Close()
		backend.Close()
		s.sessions.Wait()
	}
}

func TestDirectQueryRequiresExactSupportedShape(t *testing.T) {
	for _, extra := range []string{"", "&codec=pcm16", "&custom_stt=enabled", "&language=multi", "&local_preview=enabled", "&onboarding=enabled", "&channels=2", "&call_id=x", "&future_option=1"} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, batchPath+extra, nil)
		req.Header.Set("Authorization", "Bearer token")
		if _, ok := directQuery(req); ok != (extra == "") {
			t.Errorf("wrong selection for %q", extra)
		}
		req.Header.Set("X-Byok-Openai", "provided")
		if _, ok := directQuery(req); ok {
			t.Fatal("BYOK routed directly")
		}
		req.Header.Del("X-Byok-Openai")
		req.URL.Path = "/v4/web/listen"
		if _, ok := directQuery(req); ok {
			t.Fatal("web routed directly")
		}
	}
}
