package main

import (
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestSupportUnitsOff(t *testing.T) {
	names := []string{"device-diagnostics", "fair-use"}
	units, err := registeredUnits().resolve(ModeFull, names)
	if err != nil || len(units) != len(names) {
		t.Fatalf("selection: %v", err)
	}
	for _, unit := range units {
		for _, r := range unit.Declaration.Routes {
			names = append(names, r.Pattern)
		}
	}
	for _, pattern := range []string{"../../deploy/apid/values*.yaml", "../../deploy/apid/routes/*.txt"} {
		files, err := filepath.Glob(pattern)
		if err != nil || len(files) == 0 {
			t.Fatalf("%s: %v", pattern, err)
		}
		for _, file := range files {
			data, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			for _, key := range names {
				if strings.Contains(string(data), key) {
					t.Errorf("%s selected by %s", key, file)
				}
			}
		}
	}
}

func TestSupportUnitsHTTP(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil {
		t.Fatal(err)
	}
	project := strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1]
	uid := redistest.Unique(t, "viewer-")
	key := redistest.Unique(t, "local-admin-")
	keys, token := firebaseFixture(t, project, uid)
	for k, v := range map[string]string{
		"REDIS_DB_HOST": host, "REDIS_DB_PORT": port, "REDIS_DB_PASSWORD": redis.Password,
		"FIRESTORE_PROJECT": project, "OMI_FLAGS_FIRESTORE_PROJECT": project, "ADMIN_KEY": key,
		"APID_FIREBASE_JWKS_FILE": keys, "ADMIN_KEY_AUTH_ENABLED": "true",
	} {
		t.Setenv(k, v)
	}
	api, _ := startSelected(t, &batch{}, "all", "--allowlist=device-diagnostics,fair-use")
	client := &http.Client{Timeout: 5 * time.Second}
	const flagged = "/v1/admin/fair-use/flagged"
	for _, tc := range []struct {
		path, header, value string
		status              int
	}{
		{flagged, "X-Admin-Key", key, 200},
		{flagged, "Secret-Key", key, 422},
		{flagged, "Authorization", "Bearer " + token, 422},
		{"/v1/admin/fair-use/case/FU-1", "X-Admin-Key", key, 404},
		{"/v1/fair-use/status", "Authorization", "Bearer " + token, 200},
		{"/v1/fair-use/status", "X-Admin-Key", key, 401},
		{"/v1/mobile/device-diagnostics", "Authorization", "Bearer " + token, 422},
	} {
		method := http.MethodGet
		if strings.HasPrefix(tc.path, "/v1/mobile/") {
			method = http.MethodPost
		}
		req, err := http.NewRequestWithContext(t.Context(), method, "http://"+api.String()+tc.path, strings.NewReader("{}"))
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set(tc.header, tc.value)
		req.Header.Set("Content-Type", "application/json")
		resp, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		body, err := io.ReadAll(resp.Body)
		if closeErr := resp.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
		if err != nil || resp.StatusCode != tc.status {
			t.Errorf("%s %s: %v %d %s", tc.path, tc.header, err, resp.StatusCode, body)
		}
	}
}
