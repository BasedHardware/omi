package gcsstore

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func TestObjects(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer access" {
			t.Error("missing bearer")
		}
		switch r.Method {
		case http.MethodPost:
			data, err := io.ReadAll(r.Body)
			if err != nil || string(data) != "jpeg" || r.Header.Get("Content-Type") != "image/jpeg" ||
				r.URL.Query().Get("ifGenerationMatch") != "0" || r.URL.Query().Get("name") != "owner/frame.jpg" {
				t.Error("bad upload")
			}
			w.WriteHeader(http.StatusPreconditionFailed)
		case http.MethodDelete:
			w.WriteHeader(http.StatusNotFound)
		case http.MethodGet:
			switch r.URL.Path {
			case "/storage/v1/b/sample-bucket/o/owner/frame.jpg":
				if _, err := io.WriteString(w, "jpeg"); err != nil {
					t.Error(err)
				}
			case "/storage/v1/b/sample-bucket/o/large":
				http.Error(w, strings.Repeat("a", 65536), http.StatusBadRequest)
			default:
				w.WriteHeader(http.StatusNotFound)
			}
		}
	}))
	defer server.Close()
	s, err := New(Config{
		Endpoint: cloudhttp.Config{HTTP: server.Client(), BaseURL: server.URL, Timeout: 3 * time.Second},
		Bucket:   "sample-bucket", Email: "speaker-fixture@example.invalid",
		Token: func(context.Context) (string, error) { return "access", nil },
		Clock: clock.Fixed{T: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)},
		SignBlob: func(_ context.Context, data []byte) ([]byte, error) {
			if !strings.HasSuffix(string(data), "f2dcf4e562557070b632b19832c2c27ab5c9806ea5f088830e652f48780046b7") {
				t.Errorf("canonical payload %q", data)
			}
			return []byte("sig"), nil
		}})
	if err != nil {
		t.Fatal(err)
	}
	o := screenframes.Object{Owner: "owner", Key: "frame"}
	if err = s.Put(ctx, call, o, []byte("jpeg")); err != nil {
		t.Fatal(err)
	}
	if err = s.Copy(ctx, call, o, o); err != nil {
		t.Fatal(err)
	}
	if err = s.Delete(ctx, call, o); err != nil {
		t.Fatal(err)
	}
	if _, err = s.Open(ctx, call, "missing"); !errors.Is(err, supportadmin.ErrNotFound) {
		t.Fatal(err)
	}
	if _, err = s.Exists(ctx, "large"); !errors.Is(err, cloudhttp.ErrLimit) {
		t.Fatal(err)
	}
	signed, err := s.SignGET(ctx, "uid-test-speakers/additional_profile_recordings/a +#é.wav", time.Hour)
	if err != nil || !strings.Contains(signed, "a%20%2B%23%C3%A9.wav?") || !strings.HasSuffix(signed, "X-Goog-SignedHeaders=host&X-Goog-Signature=736967") {
		t.Fatal(signed, err)
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if _, err = s.Download(stopped, "missing"); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}

func TestProfileListing(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		if q.Get("prefix") != "owner/" {
			t.Error(q)
		}
		if q.Get("pageToken") == "" {
			http.Error(w, `{"nextPageToken":"next"}`, http.StatusOK)
			return
		}
		if q.Get("pageToken") != "next" {
			t.Error(q)
		}
		http.Error(w, `{"items":[{"name":"owner/sample.wav"}]}`, http.StatusOK)
	}))
	defer server.Close()
	endpoint := cloudhttp.Config{HTTP: server.Client(), BaseURL: server.URL, Timeout: time.Second}
	s, err := NewWithIAM(Config{
		Endpoint: endpoint, Bucket: "profiles", Email: "sa@test",
		Clock: clock.Fixed{}, Token: func(context.Context) (string, error) { return "access", nil },
	}, endpoint)
	if err != nil {
		t.Fatal(err)
	}
	names, err := s.List(t.Context(), "owner/")
	if err != nil || len(names) != 1 || names[0] != "owner/sample.wav" {
		t.Fatal(names, err)
	}
}
