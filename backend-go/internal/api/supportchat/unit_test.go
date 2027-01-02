package supportchat

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const testSecret = "test-messenger-secret-0123456789abcdef"

var testNow = time.Date(2027, 1, 2, 3, 4, 5, 0, time.UTC)

func post(t *testing.T, secret, authorization string) (*httptest.ResponseRecorder, *apitest.Kit) {
	t.Helper()
	kit := apitest.Open(t, Unit(secret, clock.Fixed{T: testNow}), apitest.Deps{
		Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity,
	})
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/users/support-chat-token", nil)
	if authorization != "" {
		req.Header.Set("Authorization", authorization)
	}
	got := httptest.NewRecorder()
	kit.Handler().ServeHTTP(got, req)
	return got, kit
}

func TestTokenIsSignedForTheCaller(t *testing.T) {
	t.Parallel()
	got, kit := post(t, " "+testSecret+"\n", apitest.Bearer("uid-test-1"))
	var body response
	if err := json.Unmarshal(got.Body.Bytes(), &body); err != nil || got.Code != http.StatusOK {
		t.Fatalf("status %d: %v", got.Code, err)
	}
	if body.UserID != "uid-test-1" || body.ExpiresIn != 3600 {
		t.Errorf("signed for %q, %d seconds", body.UserID, body.ExpiresIn)
	}
	parts := strings.Split(body.Token, ".")
	if len(parts) != 3 {
		t.Fatalf("%d token parts", len(parts))
	}
	mac := hmac.New(sha256.New, []byte(testSecret))
	mac.Write([]byte(parts[0] + "." + parts[1]))
	if base64.RawURLEncoding.EncodeToString(mac.Sum(nil)) != parts[2] {
		t.Error("the signature does not verify")
	}
	for i, want := range []string{`{"alg":"HS256","typ":"JWT"}`, `{"user_id":"uid-test-1","exp":1798862645}`} {
		if part, err := base64.RawURLEncoding.DecodeString(parts[i]); err != nil || string(part) != want {
			t.Errorf("part %d: %s, %v", i, part, err)
		}
	}
	if logs := string(kit.Logs()); strings.Contains(logs, body.Token) || strings.Contains(logs, testSecret) {
		t.Error("the token or the secret reached the log")
	}
}

func TestWithoutASecretTheTokenIsUnavailable(t *testing.T) {
	t.Parallel()
	for _, secret := range []string{"", " \n"} {
		got, _ := post(t, secret, apitest.Bearer("uid-test-1"))
		if got.Code != http.StatusNotFound || strings.TrimSpace(got.Body.String()) != `{"detail":"Support chat token unavailable"}` {
			t.Errorf("secret %q: %d %s", secret, got.Code, got.Body)
		}
	}
}

func TestAnUnauthenticatedCallerIsRefused(t *testing.T) {
	t.Parallel()
	if got, _ := post(t, testSecret, ""); got.Code != http.StatusUnauthorized {
		t.Errorf("status %d", got.Code)
	}
}

func TestPolicyMatchesPython(t *testing.T) {
	t.Parallel()
	apitest.CheckPolicies(t, Unit(testSecret, clock.System{}))
}
