package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestFinishDispatch(t *testing.T) {
	for _, status := range []int{200, 307, 429, 500} {
		audio := strings.Repeat("a", 100)
		upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.RequestURI() != "/v2/transcribe" || r.Header.Get("X-Omi-STT-Surface") != "finish" || r.Header.Get("Authorization") != "" {
				t.Error("unexpected upstream headers")
			}
			file, _, err := r.FormFile("file")
			if err != nil {
				t.Error(err)
				return
			}
			data, err := io.ReadAll(file)
			if closeErr := file.Close(); err != nil || closeErr != nil || string(data) != audio {
				t.Error("changed audio")
			}
			if status == 307 {
				w.Header().Set("Location", "/unexpected")
			}
			w.WriteHeader(status)
			if _, err := io.WriteString(w, "upstream"); err != nil {
				t.Error(err)
			}
		}))
		defer upstream.Close()
		endpoint, err := finishEndpoint(upstream.URL)
		if err != nil {
			t.Fatal(err)
		}
		handler := finishHandler(upstream.Client().Transport, endpoint)
		request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/finish", strings.NewReader(audio))
		request.Header.Set("Authorization", "private")
		result := httptest.NewRecorder()
		handler.ServeHTTP(result, request)
		if status == 200 && (result.Code != 200 || result.Body.String() != "upstream") || status != 200 && (result.Code != 502 || result.Body.Len() != 0) {
			t.Fatal("unexpected dispatch response")
		}
		result = httptest.NewRecorder()
		handler.ServeHTTP(result, httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/finish", nil))
		if result.Code != 400 {
			t.Fatal("accepted empty upload")
		}
	}
}

func TestFinishConfig(t *testing.T) {
	for _, origin := range []string{"", "http://:80", "file:///tmp", "http://a@b", "http://b/other", "https://b?a=b", "https://b#c"} {
		if _, err := finishEndpoint(origin); err == nil {
			t.Errorf("accepted invalid origin %q", origin)
		}
	}
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	socket := filepath.Join(dir, "finish.sock")
	if !privateSocketPath(socket) || privateSocketPath("relative.sock") || privateSocketPath(dir+"/../finish.sock") {
		t.Fatal("unexpected socket path policy")
	}
	if err := os.Chmod(dir, 0755); err != nil {
		t.Fatal(err)
	}
	if privateSocketPath(socket) {
		t.Fatal("accepted shared directory")
	}
}
