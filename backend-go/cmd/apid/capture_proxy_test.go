package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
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

func TestAudioSourceForward(t *testing.T) {
	db := docstoretest.Open(t)
	const uid = "test-audio-reader"
	original := "bp_wh_" + strings.Repeat("a", 64)
	row := map[string]any{"id": "c", "audio_files": []any{map[string]any{"id": "a", "chunk_timestamps": []any{1.5}}}, "record_wal_original_v1": 1, "record_wal_original_ids_v1": []string{original}}
	if _, err := db.Raw.Doc("users/"+uid+"/conversations/c").Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{"/v1/sync/audio/c/a?format=pcm", "/v1/sync/audio/c/" + original} {
		proxy := syncProxy(ModeRoutes)
		rp, ok := proxy.Handler.(*httputil.ReverseProxy)
		if !ok {
			t.Fatal("missing proxy")
		}
		rp.Transport = uploadTransport(func(r *http.Request) (*http.Response, error) {
			if r.URL.RequestURI() != path || r.Header.Get("Range") != "bytes=0-1" || r.Header.Get("Authorization") != apitest.Bearer(uid) || r.Method != http.MethodGet {
				t.Error("lost playback request")
			}
			return incumbentReply(http.StatusPartialContent, "ok"), nil
		})
		unit := synchttp.AudioFileUnit(synchttp.AudioPorts{Row: syncstore.PlaybackRow(db.Store, allowsPlayback)})
		kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity, UploadProxy: proxy})
		r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
		r.Header.Set("Range", "bytes=0-1")
		r.Header.Set("Authorization", apitest.Bearer(uid))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, r)
		if w.Code != http.StatusPartialContent || w.Body.String() != "ok" {
			t.Fatalf("source response %d %s", w.Code, w.Body)
		}
	}
}
