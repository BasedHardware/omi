package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestCaptureForward(t *testing.T) {
	for _, tc := range []struct {
		name         string
		hit, unknown bool
	}{
		{"verified", true, false}, {"unknown length", false, true}, {"evidence", false, true}, {"unsigned", false, true}, {"scratch unavailable", false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			scope := captureScope(func(ctx context.Context, _, _ string) (context.Context, func(int)) { return ctx, func(int) {} })
			ctx, done := scope(t.Context(), "POST", capturePath)
			defer done(202)
			req := httptest.NewRequestWithContext(ctx, "POST", capturePath+"?conversation_id=c&audio_start_seconds=2", strings.NewReader("sparse"))
			req.Header.Set("Content-Type", "multipart/form-data; boundary=original")
			req.Header.Set("X-Omi-Shared-Receipt", "descriptor")
			req.Header.Set("Authorization", "Bearer synthetic")
			switch tc.name {
			case "evidence":
				req.Header.Set("X-Omi-Capture-Evidence", "{}")
			case "unsigned":
				req.URL.RawQuery += "&recording_session_id=s"
			case "unknown length":
				req.ContentLength = -1
			}
			proxy := syncProxy(ModeRoutes)
			if proxy.Candidate(req) == tc.unknown {
				t.Fatal("wrong candidate")
			}
			if tc.hit {
				if err := submitCapture(ctx, apitest.CallForTest(t, "owner"), "capture.bin", []byte("expanded")); err != nil {
					t.Fatal(err)
				}
			}
			rp, ok := proxy.Handler.(*httputil.ReverseProxy)
			if !ok {
				t.Fatal("missing proxy")
			}
			rp.Transport = uploadTransport(func(r *http.Request) (*http.Response, error) {
				if r.URL.RawQuery != req.URL.RawQuery || r.Header.Get("Authorization") != "Bearer synthetic" {
					t.Fatal("lost request context")
				}
				if tc.hit {
					if r.URL.Path != "/v2/sync-local-files" {
						t.Fatal("missing intake")
					}
					reader, err := r.MultipartReader()
					if err != nil {
						t.Fatal(err)
					}
					part, err := reader.NextPart()
					if err != nil {
						t.Fatal(err)
					}
					b, err := io.ReadAll(part)
					if err != nil || part.FileName() != "capture.bin" || part.FormName() != "files" || string(b) != "expanded" {
						t.Fatal("incorrect intake multipart")
					}
				} else {
					b, err := io.ReadAll(r.Body)
					if err != nil || r.URL.Path != capturePath || string(b) != "sparse" {
						t.Fatal("incorrect sparse retry")
					}
				}
				return incumbentReply(202, "queued"), nil
			})
			w := httptest.NewRecorder()
			rp.ServeHTTP(w, req)
			if w.Code != 202 || w.Body.String() != "queued" {
				t.Fatal("lost intake response")
			}
		})
	}
}
