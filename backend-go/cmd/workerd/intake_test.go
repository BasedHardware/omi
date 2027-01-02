package main

import (
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestBatchIntakeConfigRequiresTLSAndSeparatePort(t *testing.T) {
	t.Parallel()
	cfg := config{firestoreProject: prodFirestoreProject, healthPort: 8080, metricsPort: 9090, erase: eraseConfig{port: 9443}}
	cfg.session.edgeKey = strings.Repeat("x", 32)
	env := map[string]string{}
	lookup := func(key string) (string, bool) { value, ok := env[key]; return value, ok }
	if err := cfg.readIntakeConfig(lookup); err == nil {
		t.Fatal("production session runtime accepted plaintext")
	}
	env["INTAKE_PORT"] = "9443"
	env["INTAKE_TLS_CERT"] = "/tls/cert"
	env["INTAKE_TLS_KEY"] = "/tls/key"
	if err := cfg.readIntakeConfig(lookup); err == nil {
		t.Fatal("intake accepted the erase port")
	}
	env["INTAKE_PORT"] = "10443"
	if err := cfg.readIntakeConfig(lookup); err != nil {
		t.Fatal(err)
	}
	cfg.session.edgeKey = ""
	if err := cfg.readIntakeConfig(lookup); err == nil {
		t.Fatal("intake accepted a missing edge key")
	}
}

func TestBatchIntakeTLSExposesOnlyBatchRoutes(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	cfg := intakeConfig{port: 10443, cert: filepath.Join(dir, "tls.crt"), key: filepath.Join(dir, "tls.key")}
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer fixture" {
			http.Error(w, "unauthorized", http.StatusUnauthorized)
			return
		}
		w.WriteHeader(http.StatusNoContent)
	})
	if _, err := openIntakeServer(cfg, handler); err == nil {
		t.Fatal("intake accepted a missing TLS key pair")
	}
	fixture := httptest.NewTLSServer(http.NotFoundHandler())
	cert := fixture.TLS.Certificates[0]
	fixture.Close()
	key, marshalErr := x509.MarshalPKCS8PrivateKey(cert.PrivateKey)
	if marshalErr != nil {
		t.Fatal(marshalErr)
	}
	for path, block := range map[string]*pem.Block{
		cfg.cert: {Type: "CERTIFICATE", Bytes: cert.Certificate[0]},
		cfg.key:  {Type: "PRIVATE KEY", Bytes: key},
	} {
		if err := os.WriteFile(path, pem.EncodeToMemory(block), 0600); err != nil {
			t.Fatal(err)
		}
	}
	intake, err := openIntakeServer(cfg, handler)
	if err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewUnstartedServer(intake.server.Handler)
	srv.TLS = intake.server.TLSConfig
	// StartTLS installs its fixture fallback certificate. Use the actual intake
	// listener's certificate callback via a client that sends the test hostname.
	srv.StartTLS()
	defer srv.Close()
	certPool := x509.NewCertPool()
	certPool.AddCert(fixture.Certificate())
	client := &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{
		RootCAs: certPool, ServerName: "example.com", MinVersion: tls.VersionTLS12,
	}}}
	defer client.CloseIdleConnections()
	for _, tc := range []struct {
		path, auth string
		status     int
	}{
		{"/internal/batch/session-ready", "Bearer fixture", http.StatusNoContent},
		{"/internal/batch/session-ready", "", http.StatusUnauthorized},
		{"/health", "Bearer fixture", http.StatusNotFound},
		{erasePath, "Bearer fixture", http.StatusNotFound},
	} {
		req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, srv.URL+tc.path, nil)
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Authorization", tc.auth)
		resp, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Fatal(closeErr)
		}
		if resp.StatusCode != tc.status {
			t.Errorf("%s returned %d, want %d", tc.path, resp.StatusCode, tc.status)
		}
	}
}
