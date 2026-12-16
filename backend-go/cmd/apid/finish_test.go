package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestFinishDispatch(t *testing.T) {
	for _, status := range []int{200, 429, 500} {
		audio := strings.Repeat("a", 100)
		upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Header.Get("X-Omi-STT-Surface") != "finish" || r.Header.Get("Authorization") != "" {
				t.Error("unexpected upstream headers")
			}
			file, _, err := r.FormFile("file")
			if err != nil {
				t.Error(err)
				return
			}
			defer file.Close()
			data, err := io.ReadAll(file)
			if err != nil || string(data) != audio {
				t.Error("changed audio")
			}
			w.WriteHeader(status)
			_, _ = io.WriteString(w, "upstream")
		}))
		defer upstream.Close()
		handler := finishHandler(&http.Client{Timeout: time.Second}, upstream.URL)
		request := httptest.NewRequest(http.MethodPost, "/finish", strings.NewReader(audio))
		request.Header.Set("Authorization", "private")
		result := httptest.NewRecorder()
		handler.ServeHTTP(result, request)
		if status == 200 && (result.Code != 200 || result.Body.String() != "upstream") || status != 200 && (result.Code != 502 || result.Body.Len() != 0) {
			t.Fatal("unexpected dispatch response")
		}
		result = httptest.NewRecorder()
		handler.ServeHTTP(result, httptest.NewRequest(http.MethodPost, "/finish", nil))
		if result.Code != 400 {
			t.Fatal("accepted empty upload")
		}
	}
}
