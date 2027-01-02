package main

import (
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestCaptureHeaderIsOptionalAndBounded(t *testing.T) {
	t.Parallel()
	read := func(raw string) (captureFacts, error) {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/", nil)
		if raw != "" {
			r.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(raw)))
		}
		return captureHeader(r)
	}
	if facts, err := read(""); err != nil || facts.V3 || facts.ClientPlatform != "" || facts.Geolocation != nil || facts.HoldAcceptedAt != nil {
		t.Fatalf("absent = %v %v", facts, err)
	}
	facts, err := read(`{"client_platform":"ios","geolocation":{"latitude":37,"longitude":-122.5,"address":"Straße 1","captured_at":"2026-01-02T03:04:05+00:00"},"v3":true}`)
	if err != nil || !facts.V3 || facts.ClientPlatform != "ios" || facts.Geolocation.Latitude != 37 || *facts.Geolocation.Address != "Straße 1" ||
		!facts.Geolocation.CapturedAt.Equal(time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)) {
		t.Fatalf("facts = %+v %v", facts, err)
	}
	for _, raw := range []string{"{", `{"geolocation":{"latitude":91,"longitude":0}}`, `{"client_platform":"` + strings.Repeat("x", 65) + `"}`} {
		if _, err := read(raw); err == nil {
			t.Fatalf("accepted %q", raw)
		}
	}
}

func TestOnlyTheHeaderCarriesTheV3Verdict(t *testing.T) {
	t.Parallel()
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/", nil)
	r.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(`{"v3":true}`)))
	chunks := make([]sessionAudioWire, 2)
	if err := stampCapture(r, chunks); err != nil || !chunks[0].Meta.V3 || !chunks[1].Meta.V3 {
		t.Fatalf("stamped = %+v %v", chunks, err)
	}
	if err := stampCapture(r, chunks); err == nil {
		t.Fatal("accepted a verdict from the body")
	}
}

func TestCaptureHeaderDatesOnlyHeldAudio(t *testing.T) {
	t.Parallel()
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
	r.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(`{"hold_accepted_at":"2026-12-01T09:30:00+00:00"}`)))
	chunks := []sessionAudioWire{{Meta: session.Metadata{HoldContent: "held"}}, {}}
	if err := stampCapture(r, chunks); err != nil || chunks[0].Meta.HoldAcceptedAt == nil || chunks[1].Meta.HoldAcceptedAt != nil {
		t.Fatalf("chunks: %+v %v", chunks, err)
	}
}

// A held file is worth more than its date: without a usable one it is accepted and its card is ordinary.
func TestCaptureHeaderDropsATimeItCannotRead(t *testing.T) {
	t.Parallel()
	for _, value := range []string{`"yesterday"`, `1791000000`, `null`, `{}`, `""`} {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
		r.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(`{"hold_accepted_at":`+value+`,"v3":true}`)))
		chunks := []sessionAudioWire{{Meta: session.Metadata{HoldContent: "held"}}}
		if err := stampCapture(r, chunks); err != nil || !chunks[0].Meta.V3 || chunks[0].Meta.HoldAcceptedAt != nil {
			t.Fatalf("%s: %+v %v", value, chunks, err)
		}
	}
}

// Python sends up to 4,096 bytes and shortens anything longer.
func TestCaptureHeaderAcceptsTheLongestOnePythonSends(t *testing.T) {
	t.Parallel()
	const head, tail = `{"hold_accepted_at":"2026-12-01T09:30:00+00:00","geolocation":{"latitude":1,"longitude":1,"address":"`, `"}}`
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
	r.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(head+strings.Repeat("x", 4096-len(head)-len(tail))+tail)))
	chunks := []sessionAudioWire{{Meta: session.Metadata{HoldContent: "held"}}}
	if err := stampCapture(r, chunks); err != nil || chunks[0].Meta.HoldAcceptedAt == nil {
		t.Fatalf("chunks: %+v %v", chunks, err)
	}
}
