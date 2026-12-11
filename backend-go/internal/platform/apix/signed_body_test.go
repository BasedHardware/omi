package apix_test

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestSignedFormBody(t *testing.T) {
	t.Parallel()
	const limit = 64
	const formType = "application/x-www-form-urlencoded"
	sign := func(body []byte) string {
		mac := hmac.New(sha256.New, []byte("apix-test-signing-key"))
		_, _ = mac.Write(body)
		return fmt.Sprintf("%x", mac.Sum(nil))
	}
	cases := []struct {
		name, body                        string
		tampered, deleting, unknownLength bool
		status, verifies, gateReads       int
	}{
		{name: "empty", status: 200, verifies: 1, gateReads: 1},
		{name: "multiple fields", body: "To=%2b123&From=client%3Aowner&Name=A+B", status: 200, verifies: 1, gateReads: 1},
		{name: "repeated keys", body: "tag=b&tag=a&tag=b&empty=", status: 200, verifies: 1, gateReads: 1},
		{name: "non-UTF-8 bytes", body: "value=\xff%FE", status: 200, verifies: 1, gateReads: 1},
		{name: "at cap", body: "data=" + strings.Repeat("x", limit-5), status: 200, verifies: 1, gateReads: 1},
		{name: "above cap", body: "data=" + strings.Repeat("x", limit-4), status: 413},
		{name: "above cap without length", body: "data=" + strings.Repeat("x", limit-4), unknownLength: true, status: 413},
		{name: "bad signature", body: "From=client%3Aowner", tampered: true, status: 403, verifies: 1},
		{name: "deleting signer", body: "From=client%3Aowner", deleting: true, status: 403, verifies: 1, gateReads: 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			policy := userPolicy()
			policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
			policy.MaxBodyBytes = limit
			signed := route(http.MethodPost, "/v1/signed-form", policy, apix.Typed(
				func(in apix.Input) ([]byte, *apix.Error) { return in.Body, nil },
				func(_ context.Context, _ apix.Call, body []byte) ([]byte, error) { return body, nil },
				func(body []byte) apix.Output {
					return apix.Output{Raw: body, Header: map[string]string{"Content-Type": formType}}
				},
			))
			verifies := 0
			signed.Verify = func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
				verifies++
				if in.Header("Content-Type") != formType ||
					!hmac.Equal([]byte(in.Header("X-Signature")), []byte(sign(in.Body))) {
					return apix.Principal{}, &apix.Error{Status: http.StatusForbidden, Reason: apix.ReasonForbidden}
				}
				return apix.Principal{Tenant: testUID}, nil
			}
			b := newBench(t, unitOf(signed))
			if tc.deleting {
				b.gate.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"})
			}
			var wire io.Reader = strings.NewReader(tc.body)
			if tc.unknownLength {
				wire = io.LimitReader(wire, int64(len(tc.body)))
			}
			req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, signed.Pattern, wire)
			req.Header.Set("Content-Type", formType)
			signedBody := tc.body
			if tc.tampered {
				signedBody += "&changed=1"
			}
			req.Header.Set("X-Signature", sign([]byte(signedBody)))
			w := httptest.NewRecorder()
			b.handler.ServeHTTP(w, req)
			if w.Code != tc.status {
				t.Fatalf("status = %d, want %d: %q", w.Code, tc.status, w.Body.String())
			}
			if tc.status == http.StatusOK && w.Body.String() != tc.body {
				t.Fatalf("handler body = %q, want %q", w.Body.String(), tc.body)
			}
			if verifies != tc.verifies || b.gate.reads != tc.gateReads {
				t.Fatalf("verifications = %d, gate reads = %d, want %d and %d", verifies, b.gate.reads, tc.verifies, tc.gateReads)
			}
		})
	}
}
