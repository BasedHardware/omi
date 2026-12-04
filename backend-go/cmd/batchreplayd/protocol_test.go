package main

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestProtocolRejectsOutOfSequenceRequests(t *testing.T) {
	t.Parallel()
	handler := (&protocol{}).routes()
	for _, tc := range []struct {
		method, path, body string
		want               int
	}{
		{"GET", "checkpoint", "", http.StatusConflict},
		{"GET", "records", "", http.StatusConflict},
		{"POST", "step", `{"step":{"do":"checkpoint"}} {}`, http.StatusBadRequest},
		{"POST", "step", `{"step":{"do":"checkpoint"}}`, http.StatusUnprocessableEntity},
		{"POST", "step", `{"step":{"do":"init"}}`, http.StatusBadRequest},
	} {
		w := httptest.NewRecorder()
		req := httptest.NewRequestWithContext(t.Context(), tc.method, "/replay/v1/"+tc.path, bytes.NewBufferString(tc.body))
		handler.ServeHTTP(w, req)
		if w.Code != tc.want {
			t.Errorf("%s %s: got %d, want %d", tc.method, tc.path, w.Code, tc.want)
		}
	}
}

func TestDatabaseRejectsNonLocalAndAlternateEndpoints(t *testing.T) {
	t.Parallel()
	for _, uri := range []string{
		"postgres://postgres@127.0.0.2:5444/postgres?sslmode=disable",
		"postgres://postgres@192.0.2.1:5444/postgres?sslmode=disable",
		"postgres://postgres@127.0.0.1:5444/postgres?sslmode=disable&host=192.0.2.1",
	} {
		if _, err := localDatabase(uri); err == nil {
			t.Error("accepted a non-replay database")
		}
	}
}
