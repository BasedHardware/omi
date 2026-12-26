package main

import (
	"io/fs"
	"net"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func marketplaceUnits() []string {
	return []string{
		"app-installs", "app-keys", "app-notification", "app-oauth", "app-pending", "app-personas",
		"app-reauthorize", "app-removal", "app-reviews", "app-summary", "app-tasks", "app-thumbnails", "app-token",
		"integration-callback", "integration-url", "integration-writes",
	}
}

func TestAppUnitsOutsideRollout(t *testing.T) {
	names := marketplaceUnits()
	var routes []string
	for _, unit := range registeredUnits() {
		if !slices.Contains(names, unit.Declaration.Name) {
			continue
		}
		for _, route := range unit.Declaration.Routes {
			routes = append(routes, route.Method+" "+route.Pattern)
		}
	}
	err := filepath.WalkDir("../../deploy/apid", func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		content := string(data)
		for _, name := range names {
			if strings.Contains(content, name) {
				t.Errorf("%s includes %s", path, name)
			}
		}
		for line := range strings.Lines(content) {
			candidate := strings.Trim(strings.TrimSpace(line), "- \"'")
			if slices.Contains(routes, candidate) {
				t.Errorf("%s includes %s", path, candidate)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestFullMarketplaceMount(t *testing.T) {
	fs := docstoretest.Open(t)
	cfg := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(cfg.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", cfg.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(fs.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("OMI_PLUGIN_TRANSPORT_JSON", "")
	t.Setenv("ANDROID_PLAY_BILLING_MIN_BUILD", "")
	t.Setenv("ADMIN_KEY", redistest.Unique(t, "test-admin-key-"))
	t.Setenv("ADMIN_KEY_AUTH_ENABLED", "true")
	b := &batch{}
	t.Cleanup(func() {
		if closeErr := b.close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	names := append(marketplaceUnits(), "appscatalog", "integrations")
	server, err := b.server(t.Context(), options{mode: ModeFull, names: names}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		method, path string
		status       int
	}{
		{"GET", "/v1/apps/public/unapproved?review_versions=true", 200},
		{"GET", "/v1/summary-app-ids", 200},
		{"POST", "/v1/oauth/token", 422},
		{"GET", "/v2/integrations/unknown/callback", 200},
		{"GET", "/v2/integrations/example/tasks?uid=example", 401},
		{"GET", "/v1/app-capabilities", 200},
	} {
		w := httptest.NewRecorder()
		req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, nil)
		if tc.path == "/v1/summary-app-ids" || strings.HasPrefix(tc.path, "/v1/apps/public/") {
			req.Header.Set("Secret-Key", os.Getenv("ADMIN_KEY"))
		}
		server.Handler().ServeHTTP(w, req)
		if w.Code != tc.status {
			t.Errorf("%s %s: status %d want %d", tc.method, tc.path, w.Code, tc.status)
		}
	}
}
