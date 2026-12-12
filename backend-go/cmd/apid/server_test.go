package main

import (
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestListenAddress(t *testing.T) {
	const allow = "--allowlist=candidatescontrol"
	for _, args := range [][]string{
		nil, {"--allowlist=*"}, {"--allowlist=candidatescontrol,stagedtasks"}, {"--allowlist=*", allow},
		{allow, allow},
		{allow, "extra"},
		{allow, "--listen=:80"},
		{allow, "--listen=0.0.0.0:80"},
		{allow, "--listen=127.0.0.1:"},
		{allow, "--listen=127.0.0.1:http"},
		{allow, "--listen=127.0.0.1:65536"},
		{allow, "--listen=[::]:80"},
		{allow, "--listen=127.0.0.1:1", "--listen=127.0.0.1:2"}} {
		if _, err := parseArgs(args); err == nil {
			t.Errorf("accepted %v", args)
		}
	}
	if opt, err := parseArgs([]string{allow}); err != nil || opt.addr != "127.0.0.1:8080" {
		t.Fatalf("default %+v, %v", opt, err)
	}
	if opt, err := parseArgs([]string{allow, "--listen=[::1]:0"}); err != nil || opt.addr != "[::1]:0" {
		t.Fatalf("IPv6 %+v, %v", opt, err)
	}
}

func TestBootRejectsInvalidConfig(t *testing.T) {
	keys, _ := firebaseFixture(t, "demo-apid", "user")
	for _, tc := range []struct{ project, host, file string }{
		{"", "127.0.0.1:1", keys}, {"production", "127.0.0.1:1", keys},
		{"demo-apid", "", keys},
		{"demo-apid", "127.0.0.1", keys},
		{"demo-apid", "127.0.0.1:0", keys},
		{"demo-apid", "localhost:123", keys},
		{"demo-apid", "192.0.2.1:123", keys},
		{"demo-apid", "127.0.0.1:1", ""},
		{"demo-apid", "127.0.0.1:1", keys + ".missing"},
		{"demo-apid", "127.0.0.1:1", t.TempDir()},
	} {
		t.Setenv("FIRESTORE_PROJECT", tc.project)
		t.Setenv("FIRESTORE_EMULATOR_HOST", tc.host)
		t.Setenv("APID_FIREBASE_JWKS_FILE", tc.file)
		ctx, cancel := context.WithTimeout(t.Context(), time.Second)
		err := run(ctx, []string{"--allowlist", candidateUnit, "--listen", "127.0.0.1:0"}, os.Stdout, registeredUnits())
		cancel()
		if err == nil || !strings.Contains(err.Error(), "APID_FIREBASE_JWKS_FILE") {
			t.Errorf("config %+v: %v", tc, err)
		}
	}
}

func TestFixture(t *testing.T) {
	path, _ := firebaseFixture(t, "demo-apid", "user")
	keys, err := loadFixture(path)
	if err != nil {
		t.Fatal(err)
	}
	var set struct {
		Keys []json.RawMessage `json:"keys"`
	}
	if err := json.Unmarshal(keys, &set); err != nil {
		t.Fatal(err)
	}
	key := string(set.Keys[0])
	for _, bad := range []string{"{", `{"keys":[]}`, strings.Repeat(" ", 65537) + string(keys),
		`{"keys":[` + key + "," + key + "]}", strings.ReplaceAll(string(keys), "demo-key", ""),
		strings.ReplaceAll(string(keys), "RS256", "RS512"), strings.ReplaceAll(string(keys), `"sig"`, `"enc"`),
		`{"keys":[{"kty":"RSA","n":"AQ","e":"AQAB","kid":"small"}]}`} {
		if err := os.WriteFile(path, []byte(bad), 0600); err != nil {
			t.Fatal(err)
		}
		if _, err := loadFixture(path); err == nil {
			t.Error("accepted invalid key set")
		}
	}
	if !json.Valid(keys) {
		t.Fatal("boot snapshot changed")
	}
}

func TestRouteBoundary(t *testing.T) {
	server := candidateServer(nil, nil)
	if server.ReadHeaderTimeout != 3*time.Second || server.ReadTimeout != 5*time.Second || server.WriteTimeout != 10*time.Second || server.IdleTimeout != 30*time.Second || !server.DisableGeneralOptionsHandler {
		t.Fatal("unexpected HTTP limits")
	}
	for _, path := range []string{"/", "/metrics", "/debug/pprof/", "/healthz/", "/ready%7a", "/v1//candidates/control", "/v1/candidates/%63ontrol", "/v1/candidates/control/", "/v1/./candidates/control"} {
		w := httptest.NewRecorder()
		server.Handler.ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil))
		if w.Code != 404 {
			t.Errorf("%s: %d", path, w.Code)
		}
	}
	for _, path := range []string{"/healthz", "/readyz", "/v1/candidates/control"} {
		for _, method := range []string{http.MethodHead, http.MethodPost, http.MethodOptions} {
			w := httptest.NewRecorder()
			server.Handler.ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), method, path, nil))
			if w.Code != 405 || w.Header().Get("Allow") != "GET" {
				t.Errorf("%s %s: %d", method, path, w.Code)
			}
		}
	}
	for _, values := range [][]string{{"Basic token"}, {"Bearer token", "Bearer other"}} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/candidates/control", nil)
		req.Header["Authorization"] = values
		w := httptest.NewRecorder()
		server.Handler.ServeHTTP(w, req)
		if w.Code != 401 {
			t.Errorf("ambiguous authorization: %d", w.Code)
		}
	}
}

func TestReadinessWithoutEmulator(t *testing.T) {
	var lc net.ListenConfig
	ln, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := ln.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	t.Setenv("FIRESTORE_EMULATOR_HOST", ln.Addr().String())
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: "demo-apid", Emulator: ln.Addr().String()})
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	server := candidateServer(docs, nil)
	for path, want := range map[string]int{"/healthz": 200, "/readyz": 503} {
		w := httptest.NewRecorder()
		server.Handler.ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil))
		if w.Code != want {
			t.Errorf("%s: %d", path, w.Code)
		}
	}
}

func TestServeDrains(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	var lc net.ListenConfig
	ln, err := lc.Listen(ctx, "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	server := candidateServer(nil, nil)
	draining := make(chan struct{})
	server.RegisterOnShutdown(func() { close(draining) })
	server.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		cancel()
		select {
		case <-draining:
			w.WriteHeader(http.StatusOK)
		case <-r.Context().Done():
			t.Error("request canceled before drain")
		}
	})
	done := make(chan error, 1)
	go func() { done <- serve(ctx, server, ln) }()
	apidRequest(t, &http.Client{Timeout: 3 * time.Second}, http.MethodGet, "http://"+ln.Addr().String(), "", 200)
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("shutdown stalled")
	}
}

func TestRegistryFixtureRequiresEmulator(t *testing.T) {
	keys, _ := firebaseFixture(t, "demo-apid", "fixture")
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	var b batch
	if err := b.configureAuth(make(apix.Authenticators), "demo-apid", ""); err == nil {
		t.Fatal("accepted local fixture without an emulator")
	}
}
