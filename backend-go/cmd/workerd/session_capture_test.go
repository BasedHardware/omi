package main

import (
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestCaptureHeaderIsOptionalAndBounded(t *testing.T) {
	read := func(raw string) (captureFacts, error) {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/", nil)
		if raw != "" {
			r.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(raw)))
		}
		return captureHeader(r)
	}
	if facts, err := read(""); err != nil || facts != (captureFacts{}) {
		t.Fatalf("absent = %v %v", facts, err)
	}
	facts, err := read(`{"client_platform":"ios","geolocation":{"latitude":37,"longitude":-122.5,"address":"Straße 1","captured_at":"2026-01-02T03:04:05+00:00"}}`)
	if err != nil || facts.ClientPlatform != "ios" || facts.Geolocation.Latitude != 37 || *facts.Geolocation.Address != "Straße 1" ||
		!facts.Geolocation.CapturedAt.Equal(time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)) {
		t.Fatalf("facts = %+v %v", facts, err)
	}
	for _, raw := range []string{"{", `{"geolocation":{"latitude":91,"longitude":0}}`, `{"client_platform":"` + strings.Repeat("x", 65) + `"}`} {
		if _, err := read(raw); err == nil {
			t.Fatalf("accepted %q", raw)
		}
	}
}
