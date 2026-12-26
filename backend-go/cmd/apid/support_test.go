package main

import (
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestAdminUnitsStayOffProduction(t *testing.T) {
	const root = "../../deploy/apid/"
	files, err := filepath.Glob(root + "routes/*")
	if err != nil || len(files) == 0 {
		t.Fatalf("route lists: %v", err)
	}
	for _, file := range append(files, root+"values-prod.yaml", root+"values.yaml", root+"canary.json", root+"waves.json") {
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		for _, key := range []string{"dev-harness", "support-cli", "/v1/support/", "fair-use"} {
			if strings.Contains(string(data), key) {
				t.Errorf("%s found in %s", key, file)
			}
		}
	}
}

func TestSupportCLIOnAPID(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", redis.Password)
	project := strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1]
	t.Setenv("FIRESTORE_PROJECT", project)
	t.Setenv("ENCRYPTION_SECRET", strings.Repeat("x", 32))
	uid := "fixture-reader"
	keys, token := firebaseFixture(t, project, uid)
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	directory := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if _, writeErr := w.Write([]byte(`{"users":[{"localId":"target","email":"fixture@example.org"}]}`)); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	defer directory.Close()
	t.Setenv("FIREBASE_AUTH_EMULATOR_HOST", strings.TrimPrefix(directory.URL, "http://"))
	api, _ := startSelected(t, &batch{}, "all", "--allowlist=support-cli")
	client := &http.Client{Timeout: 5 * time.Second}
	defer client.CloseIdleConnections()
	base := "http://" + api.String() + "/v1/support/"
	apidRequest(t, client, "GET", base+"health", "", 404)
	for _, tc := range []struct {
		role   string
		status int
	}{{"admin", 403}, {"support:read", 200}, {"support:write", 403}} {
		if _, err = bench.Raw.Doc("supportData/"+uid).Set(t.Context(), map[string]any{"role": tc.role}); err != nil {
			t.Fatal(err)
		}
		for _, request := range []string{"lookup?email=fixture@example.org", "trace?email=fixture@example.org&from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"} {
			apidRequest(t, client, "GET", base+request, token, tc.status)
		}
	}
	audit, err := bench.Raw.Collection("support_audit_log").Documents(t.Context()).GetAll()
	if err != nil || len(audit) != 2 {
		t.Fatalf("audit count %d, %v", len(audit), err)
	}
}
