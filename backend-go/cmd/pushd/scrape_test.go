package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
)

func TestPythonMetricsRoute(t *testing.T) {
	data, err := os.ReadFile("testdata/scrapes.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Secret string  `json:"secret"`
		Header *string `json:"header"`
		Status int     `json:"status"`
		Media  string  `json:"media"`
		Body   string  `json:"body"`
	}
	if err = json.Unmarshal(data, &cases); err != nil {
		t.Fatal(err)
	}
	for i, tc := range cases {
		cfg, readErr := readConfig(env(map[string]string{"METRICS_SECRET": tc.Secret}))
		if readErr != nil {
			t.Fatal(readErr)
		}
		cfg.mode = modeServe
		s := newServer(cfg, sinks{}, newMetrics(), nil)
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/metrics", nil)
		if tc.Header != nil {
			req.Header.Set("Authorization", *tc.Header)
		}
		rec := httptest.NewRecorder()
		s.routes(t.Context()).ServeHTTP(rec, req)
		response := rec.Result()
		closeBody(t, response)
		// Go services allow the chart scraper when no secret is configured.
		if tc.Secret == "" {
			if rec.Code != http.StatusOK {
				t.Errorf("case %d: unauthenticated scrape returned %d", i, rec.Code)
			}
			continue
		}
		if rec.Code != tc.Status || response.Header.Get("Content-Type") != tc.Media {
			t.Errorf("case %d: status %d, media %q", i, rec.Code, rec.Header().Get("Content-Type"))
			continue
		}
		if tc.Status == 200 {
			if !strings.Contains(rec.Body.String(), "pusher_active_ws_connections ") {
				t.Error("missing socket gauge")
			}
		} else if rec.Body.String() != tc.Body {
			t.Errorf("case %d: unexpected response", i)
		}
	}
}

func TestMetricsWithoutSecret(t *testing.T) {
	for _, mode := range []string{modeShadow, "mirror", modeServe} {
		cfg := testConfig()
		cfg.mode = mode
		if mode == "mirror" {
			cfg.mode, cfg.mirrorOnly = modeShadow, true
		}
		rec := httptest.NewRecorder()
		newServer(cfg, sinks{}, newMetrics(), nil).routes(t.Context()).ServeHTTP(rec,
			httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/metrics", nil))
		if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "pusher_active_ws_connections ") {
			t.Errorf("%s scrape returned %d or missing socket gauge", mode, rec.Code)
		}
	}
}
