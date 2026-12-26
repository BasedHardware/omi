package main

import (
	"bytes"
	"encoding/json"
	"net/http/httptest"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/desktop"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestDesktopPublicPython(t *testing.T) {
	var rows []struct {
		Path    string            `json:"path"`
		Variant string            `json:"variant"`
		Env     map[string]string `json:"env"`
		Status  int               `json:"status"`
		Kind    string            `json:"kind"`
		Body    any               `json:"body"`
	}
	readDesktopData(t, "desktop_public", &rows)
	live := redistest.Open(t, os.Getenv)
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1"})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := down.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	for _, r := range rows {
		t.Run(r.Path+"-"+r.Variant, func(t *testing.T) {
			for _, name := range []string{"OMI_DESKTOP_RELEASE_TAG", "OMI_DESKTOP_RELEASE_SHA", "OMI_DESKTOP_RELEASE_CHANNEL", "OMI_DESKTOP_BACKEND_RELEASE_SHA", "OMI_DESKTOP_BACKEND_RELEASE_CHANNEL", "OMI_BACKEND_RELEASE_SHA"} {
				t.Setenv(name, r.Env[name])
				if _, ok := r.Env[name]; !ok {
					if unsetErr := os.Unsetenv(name); unsetErr != nil {
						t.Fatal(unsetErr)
					}
				}
			}
			b := batch{redis: live}
			if r.Variant == "down" {
				b.redis = down
			}
			unit, buildErr := b.desktop()
			if r.Variant == "unconfigured" {
				unit, buildErr = desktop.New(desktop.Config{}, nil, func(string) bool { return false })
			}
			if buildErr != nil {
				t.Fatal(buildErr)
			}
			kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
			got := httptest.NewRecorder()
			kit.Handler().ServeHTTP(got, httptest.NewRequestWithContext(t.Context(), "GET", r.Path, nil))
			if got.Code != r.Status || got.Header().Get("Content-Type") != r.Kind {
				t.Fatalf("response %d %v", got.Code, got.Header())
			}
			var body any = got.Body.String()
			if r.Kind == "application/json" {
				if decodeErr := json.Unmarshal(got.Body.Bytes(), &body); decodeErr != nil {
					t.Fatal(decodeErr)
				}
			}
			if r.Path == "/" || r.Path == "/health" {
				want, ok := r.Body.(map[string]any)
				if !ok || want["runtime_implementation"] != "python" {
					t.Fatal("missing Python identity")
				}
				want["runtime_implementation"] = "go" // Desktop design D-5.
			}
			a, gotErr := json.Marshal(body)
			bJSON, wantErr := json.Marshal(r.Body)
			if gotErr != nil || wantErr != nil || !bytes.Equal(a, bJSON) {
				t.Errorf("got %v, expected %v", body, r.Body)
			}
		})
	}
}
