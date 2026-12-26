package apidreplay

import (
	"crypto/sha256"
	"encoding/base64"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestXAccount(t *testing.T) {
	replay(t, "../../internal/api/integrationstail/testdata/x-account", func(_ *testing.T, e env) apix.Unit {
		s := integrationstailstore.Store{Docs: e.Docs, Redis: e.Redis, ClientID: e.Variables["X_OAUTH_CLIENT_ID"], Callback: e.Variables["X_OAUTH_REDIRECT_URI"]}
		if scopes := e.Variables["X_OAUTH_SCOPES"]; scopes != "" {
			s.Scopes = &scopes
		}
		return integrationstail.XAccount(s, e.Clock)
	})
}

func xURL(t *testing.T, body any) (string, string, string) {
	t.Helper()
	raw, ok := asObject(body)["auth_url"].(string)
	u, err := url.Parse(raw)
	if !ok || err != nil {
		t.Fatal("missing X URL")
	}
	q := u.Query()
	state := q.Get("state")
	nonce, err := base64.RawURLEncoding.DecodeString(state)
	if err != nil || len(nonce) != 32 {
		t.Fatal("invalid OAuth state")
	}
	return raw, state, q.Get("code_challenge")
}

// Each runtime draws independent random bytes. Verify both challenges before
// comparing the complete URLs and the Redis entries with the same random fields.
func compareXState(t *testing.T, rdb *redisx.Client, got *httptest.ResponseRecorder, want *outcome, after map[string]any) {
	t.Helper()
	_, state, challenge := xURL(t, responseBody(got))
	pyURL, pyState, pyChallenge := xURL(t, want.Body)
	key := "x_oauth_state:" + state
	value, ok, err := rdb.Get(t.Context(), key)
	if err != nil || !ok {
		t.Fatal("OAuth state not persisted")
	}
	defer func() {
		if _, delErr := rdb.Del(t.Context(), key); delErr != nil {
			t.Error(delErr)
		}
	}()
	ttl, exists, expires, err := rdb.TTL(t.Context(), key)
	if err != nil || !exists || !expires {
		t.Fatal("OAuth state not expiring")
	}
	pyKey := "x_oauth_state:" + pyState
	entry := asObject(want.RedisChanged[pyKey])
	pyValue, ok := entry["value"].(string)
	if !ok {
		t.Fatal("Python state missing")
	}
	verifier := checkChallenge(t, value, challenge)
	pyVerifier := checkChallenge(t, pyValue, pyChallenge)
	asObject(want.Body)["auth_url"] = strings.NewReplacer(pyState, state, pyChallenge, challenge).Replace(pyURL)
	entry["value"] = strings.Replace(pyValue, pyVerifier, verifier, 1)
	delete(want.RedisChanged, pyKey)
	want.RedisChanged[key] = entry
	after[key] = map[string]any{"type": "string", "ttl": int64(ttl.Seconds()), "value": value}
}

func checkChallenge(t *testing.T, value, challenge string) string {
	t.Helper()
	fields := strings.Split(value, "\n")
	if len(fields) != 3 {
		t.Fatal("invalid state payload")
	}
	raw, err := base64.RawURLEncoding.DecodeString(fields[1])
	sum := sha256.Sum256([]byte(fields[1]))
	if err != nil || len(raw) != 64 || base64.RawURLEncoding.EncodeToString(sum[:]) != challenge {
		t.Fatal("invalid PKCE challenge")
	}
	return fields[1]
}
