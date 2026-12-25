package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionOwnerProofBindsMethodAndPath(t *testing.T) {
	secret := []byte("synthetic-edge-key-at-least-32-bytes")
	s := sessionHTTP{secret: secret, clock: clock.Fixed{T: time.Unix(100, 0)}}
	path := sessionStatusPath + "bp_go_example"
	proof := func(method, path, subject string) string {
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(method + "\n" + path + "\n" + subject))
		return subject + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	}
	subject := base64.RawURLEncoding.EncodeToString([]byte("owner"))
	for _, enabled := range []bool{false, true} {
		edge := newSessionHTTP(config{quietRecovery: enabled, session: sessionConfig{nativeRecord: enabled}}, s)
		mux := http.NewServeMux()
		edge.mount(mux)
		const readyPath = "/internal/batch/session-native-ready"
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, readyPath, nil)
		denied := httptest.NewRecorder()
		mux.ServeHTTP(denied, req)
		if denied.Code != http.StatusUnauthorized {
			t.Fatal("unsigned native readiness request accepted")
		}
		req.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, readyPath, subject+":125"))
		response := httptest.NewRecorder()
		mux.ServeHTTP(response, req)
		var ready map[string]any
		if response.Code != http.StatusOK || json.Unmarshal(response.Body.Bytes(), &ready) != nil ||
			ready["version"] != float64(1) || ready["native_record"] != enabled ||
			ready["deletions_erase_audio"] != !enabled {
			t.Fatal("native readiness did not match the admission switch")
		}
	}
	request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":125"))
	if got := s.owner(request).uid; got != "owner" {
		t.Fatal(got)
	}
	request.URL.Path += "-different"
	if got := s.owner(request).uid; got != "" {
		t.Fatal("proof reused on a different handle")
	}
	request.URL.Path = path
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":99"))
	if got := s.owner(request).uid; got != "" {
		t.Fatal("expired proof accepted")
	}
	request = httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":125:byok"))
	if got := s.owner(request).uid; got != "" {
		t.Fatal("funding claim accepted outside admission")
	}
	enabled := s
	enabled.byok = true
	for _, tc := range []struct {
		edge    sessionHTTP
		claim   string
		status  int
		funding session.Funding
	}{
		{s, ":125:byok", http.StatusForbidden, ""},
		{enabled, ":125:byok", http.StatusNoContent, session.BYOKFunded},
		{enabled, ":125:platform", http.StatusNoContent, session.PlatformFunded},
		{s, ":125:platform", http.StatusNoContent, session.PlatformFunded},
		{enabled, ":125", http.StatusUnauthorized, ""},
		{enabled, ":125:", http.StatusUnauthorized, ""},
		{enabled, ":125:BYOK", http.StatusUnauthorized, ""},
		{enabled, ":125:byok:platform", http.StatusUnauthorized, ""},
		{enabled, ":125:already_paid", http.StatusUnauthorized, ""},
	} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
		req.Header.Set("X-Omi-Session-Owner", proof(http.MethodPost, req.URL.Path, subject+tc.claim))
		response := httptest.NewRecorder()
		var funded session.Funding
		tc.edge.authFunded(func(w http.ResponseWriter, _ *http.Request, proof sessionOwnerProof) {
			funded = proof.funding
			w.WriteHeader(http.StatusNoContent)
		})(response, req)
		if tc.status != http.StatusNoContent && response.Header().Get("X-Omi-Session-Rejection") == "" {
			t.Errorf("%q: missing admission rejection tag for status %d", tc.claim, response.Code)
		}
		if response.Code != tc.status || funded != tc.funding {
			t.Errorf("%q byok=%t admission = %d %q, want %d %q", tc.claim, tc.edge.byok, response.Code, funded, tc.status, tc.funding)
		}
	}
	// A BYOK proof signed for one owner cannot be replayed as another owner's.
	request = httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
	signed := proof(http.MethodPost, sessionAdmissionPath, subject+":125:byok")
	other := base64.RawURLEncoding.EncodeToString([]byte("other"))
	request.Header.Set("X-Omi-Session-Owner", other+signed[len(subject):])
	if got := enabled.owner(request); got.uid != "" || got.funding != "" {
		t.Fatalf("re-addressed BYOK proof accepted: %+v", got)
	}
}

func TestSessionAdmissionAcceptsOnlyWithinTheProofExpiry(t *testing.T) {
	secret := bytes.Repeat([]byte("k"), 32)
	subject := base64.RawURLEncoding.EncodeToString([]byte("owner"))
	sign := func(encoded string) string {
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(http.MethodPost + "\n" + sessionAdmissionPath + "\n" + encoded))
		return encoded + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	}
	// The subject format is unchanged: old and new callers send <uid>:<expiry>:<funding>.
	request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
	request.Header.Set("X-Omi-Session-Owner", sign(subject+":125:platform"))
	proof := sessionHTTP{secret: secret, clock: clock.Fixed{T: time.Unix(100, 0)}}.owner(request)
	if proof.uid != "owner" || !proof.expires.Equal(time.Unix(125, 0)) {
		t.Fatalf("proof = %+v", proof)
	}

	body, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh",
		Chunks: []sessionAudioWire{{Bytes: silentSessionWAV(), Capture: 100, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1}}}})
	if err != nil {
		t.Fatal(err)
	}
	var outcomes []string
	stored := error(nil)
	admit := func(now, expires time.Time) (int, int, time.Duration) {
		t.Helper()
		calls, limit := 0, time.Duration(0)
		edge := sessionHTTP{clock: clock.Fixed{T: now}, observeIntake: func(o string) { outcomes = append(outcomes, o) },
			admitUpload: func(ctx context.Context, _ string, _ sessionprivacy.PrepareCaptures, _ float64, _ func() error) error {
				calls++
				deadline, ok := ctx.Deadline()
				if !ok {
					t.Fatal("admission ran without a deadline")
				}
				limit = time.Until(deadline)
				return stored
			}}
		response := httptest.NewRecorder()
		edge.admit(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)),
			sessionOwnerProof{uid: "owner", expires: expires})
		return response.Code, calls, limit
	}
	// The proof expired while the body was sent: refused after decoding, nothing admitted.
	if code, calls, _ := admit(time.Unix(200, 0), time.Unix(200, 0)); code != http.StatusUnauthorized || calls != 0 {
		t.Fatalf("expired proof = %d with %d admissions", code, calls)
	}
	// The store's fence refused the commit: the same answer, counted the same way.
	stored = session.ErrExpired
	if code, _, _ := admit(time.Unix(100, 0), time.Unix(110, 0)); code != http.StatusUnauthorized {
		t.Fatalf("fenced admission = %d", code)
	}
	stored = nil
	if !slices.Equal(outcomes, []string{"expired", "expired"}) {
		t.Fatalf("intake outcomes = %v", outcomes)
	}
	outcomes = nil
	// Admission runs under the proof's remaining life, capped at 25 s.
	for _, tc := range []struct {
		expires  int64
		min, max time.Duration
	}{{110, 9 * time.Second, 10 * time.Second}, {1000, 24 * time.Second, 25 * time.Second}} {
		code, calls, limit := admit(time.Unix(100, 0), time.Unix(tc.expires, 0))
		if code != http.StatusOK || calls != 1 || limit <= tc.min || limit > tc.max {
			t.Fatalf("expires %d: code %d, %d admissions, deadline in %s", tc.expires, code, calls, limit)
		}
	}
}
