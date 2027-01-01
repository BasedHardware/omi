package main

import (
	"context"
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

func censusRequest(t *testing.T) *http.Request {
	t.Helper()
	uri := strings.Replace(batchPath, "pcm16", "opus", 1) + "&audio_custody=1&capture_receipts=1&uid=owner_probe"
	r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, uri, nil)
	token := "x." + base64.RawURLEncoding.EncodeToString([]byte(`{"sub":"owner_probe"}`)) + ".x"
	r.Header.Set("Authorization", "Bearer "+token)
	r.Header.Set("X-App-Platform", "iOS")
	r.Header.Set("X-Device-Id-Hash", "deadbeef")
	return r
}

func TestCensusHandshakePartition(t *testing.T) {
	for _, tc := range []struct {
		name   string
		change func(*http.Request)
		want   socketClass
	}{
		{"candidate", func(*http.Request) {}, candidate},
		{"custom", func(r *http.Request) { r.URL.RawQuery += "&custom_stt=enabled" }, customSTT},
		{"web", func(r *http.Request) { r.URL.Path = "/v4/web/listen"; r.URL.RawQuery += "&custom_stt=enabled" }, webListen},
		{"words", func(r *http.Request) { r.URL.Path = "/v4/live-words" }, liveWords},
		{"receipt", func(r *http.Request) {
			r.URL.RawQuery = strings.Replace(r.URL.RawQuery, "capture_receipts=1", "capture_receipts=0", 1)
		}, noReceipt},
		{"mobile", func(r *http.Request) { r.Header.Set("X-App-Platform", "macos") }, invalidMobile},
		{"device", func(r *http.Request) { r.Header.Add("X-Device-Id-Hash", "33333333") }, invalidMobile},
		{"origin", func(r *http.Request) { r.URL.RawQuery = strings.Replace(r.URL.RawQuery, "123e4567", "invalid", 1) }, invalidMobile},
		{"byok", func(r *http.Request) { r.Header.Set("X-Byok-Test", "ignored") }, unsupported},
		{"duplicate", func(r *http.Request) { r.URL.RawQuery += "&source=phone" }, unsupported},
		{"other language", func(r *http.Request) {
			r.URL.RawQuery = strings.Replace(r.URL.RawQuery, "language=en", "language=auto", 1)
		}, unsupported},
		{"subject", func(r *http.Request) { r.Header.Set("Authorization", "Bearer broken") }, invalidSubject},
		{"mismatch", func(r *http.Request) {
			r.URL.RawQuery = strings.Replace(r.URL.RawQuery, "uid=owner_probe", "uid=someone_else", 1)
		}, invalidSubject},
	} {
		t.Run(tc.name, func(t *testing.T) {
			r := censusRequest(t)
			tc.change(r)
			if got := proxyClass(r, bearer(r.Header.Get("Authorization"))); got != tc.want {
				t.Fatalf("class %s, want %s", classNames[got], classNames[tc.want])
			}
		})
	}
}

func scrapeCensus(t *testing.T, h http.Handler) string {
	t.Helper()
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/metrics", nil))
	if rec.Code != 200 {
		t.Fatalf("scrape: %d", rec.Code)
	}
	return rec.Body.String()
}

func TestCensusCountsOverlapThroughScrapeAndClose(t *testing.T) {
	wall := &clock.Fixed{T: time.Unix(100, 0)}
	srv, registry, err := newServer(config{}, nil)
	if err != nil {
		t.Fatal(err)
	}
	h := srv.routes(registry)
	srv.census[candidate].wall = wall
	first := srv.track("cohort", candidate)
	wall.T = wall.T.Add(10 * time.Second)
	second := srv.track("edge_refused", candidate)
	wall.T = wall.T.Add(30 * time.Second)
	check := func(want string) {
		t.Helper()
		metrics := scrapeCensus(t, h)
		if !strings.Contains(metrics, `omi_listend_socket_seconds_total{class="candidate"} `+want+"\n") ||
			!strings.Contains(metrics, `omi_listend_socket_starts_total{class="candidate"} 2`+"\n") {
			t.Fatalf("wrong occupancy for %s", want)
		}
	}
	check("70")
	first()
	wall.T = wall.T.Add(5 * time.Second)
	second()
	wall.T = wall.T.Add(time.Hour)
	check("75")
}

func TestCensusZeroProxyAndFailedUpstream(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v4/web/listen" {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		ws, err := upgrade(w, r, "")
		if err != nil {
			t.Error(err)
			return
		}
		defer closeQuietly(ws)
		if err = ws.WriteMessage(websocket.TextMessage, []byte("connected")); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(backend.Close)
	target, err := url.Parse(wsURL(backend.URL))
	if err != nil {
		t.Fatal(err)
	}
	s, registry, err := newServer(config{upstream: *target}, nil)
	if err != nil {
		t.Fatal(err)
	}
	// No verifier, model or production authority is needed to observe shape.
	if s.prepareBatch != nil || s.model != nil || s.verifier != nil {
		t.Fatal("zero initialized direct clients")
	}
	h := s.routes(registry)
	relay := httptest.NewServer(h)
	t.Cleanup(relay.Close)
	req := censusRequest(t)
	conn := dialRelay(t, relay.URL+req.URL.RequestURI(), req.Header)
	if _, data, readErr := conn.ReadMessage(); readErr != nil || string(data) != "connected" {
		t.Fatalf("proxy failed: %v", readErr)
	}
	closeQuietly(conn)
	_, resp, err := websocket.DefaultDialer.DialContext(t.Context(), wsURL(relay.URL)+"/v4/web/listen", nil)
	if resp != nil {
		defer closeQuietly(resp.Body)
	}
	if err == nil || resp == nil || resp.StatusCode != http.StatusForbidden {
		t.Fatal("expected upstream rejection")
	}
	s.sessions.Wait()
	metrics := scrapeCensus(t, h)
	for _, needle := range []string{`omi_listend_socket_starts_total{class="candidate"} 1`, `omi_listend_socket_starts_total{class="web"} 0`, `omi_listend_active_sessions{admission="direct_batch"} 0`, "omi_listend_direct_percent 0", "omi_listend_direct_ready 0"} {
		if !strings.Contains(metrics, needle+"\n") {
			t.Fatalf("missing %q", needle)
		}
	}
	for _, secret := range []string{"owner_probe", "deadbeef", "123e4567", req.Header.Get("Authorization"), req.URL.RawQuery} {
		if strings.Contains(metrics, secret) {
			t.Fatal("handshake value leaked to scrape")
		}
	}
}

func TestCensusReadinessAndRollback(t *testing.T) {
	s, registry, err := newServer(config{directPercent: 1}, nil)
	if err != nil {
		t.Fatal(err)
	}
	h := s.routes(registry)
	check := func(code int, ready string) {
		t.Helper()
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/readyz", nil))
		if rec.Code != code || !strings.Contains(scrapeCensus(t, h), "omi_listend_direct_ready "+ready+"\n") {
			t.Fatalf("readiness %d, want %d/%s", rec.Code, code, ready)
		}
	}
	check(503, "0")
	s.model = &trackingModel{}
	s.verifier = &firebaseauth.Verifier{}
	check(503, "0")
	s.prepareBatch = func(context.Context, string, *http.Request) (listen.Batch, bool) {
		t.Fatal("readiness invoked admission")
		return listen.Batch{}, false
	}
	check(503, "0")
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("OMI_DEPLOYMENT", "")
	wall := &clock.Fixed{T: policyNow()}
	s.wall = wall
	pin, ok := loadPolicy(policyFixture(t, validPolicy), "based-hardware", "omi-uc1", wall.Now())
	if !ok {
		t.Fatal("snapshot rejected")
	}
	s.policy = pin
	check(200, "1")
	wall.T = wall.T.Add(time.Hour)
	check(503, "0")
	s.directPercent = 0
	check(200, "0")
	s.startDrain()
	check(503, "0")
}
