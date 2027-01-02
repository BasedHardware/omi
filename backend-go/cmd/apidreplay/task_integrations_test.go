package apidreplay

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestTaskOAuthPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "task-oauth"), func(_ *testing.T, e env) apix.Unit {
		return taskintegrations.OAuthUnit(taskintegrationsstore.OAuthStates{Redis: e.Redis}, e.Clock, func(k string) string { return e.Variables[k] })
	})
}

func TestTaskSettingsPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "task-settings"), func(_ *testing.T, e env) apix.Unit {
		return taskintegrations.SettingsUnit(taskintegrationsstore.New(e.Docs, nil, nil, nil), e.Clock)
	})
}

func TestXAccountPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "x-account"), func(_ *testing.T, e env) apix.Unit {
		store := integrationstailstore.Store{Docs: e.Docs, Redis: e.Redis}
		if e.Variables["X_OAUTH_CLIENT_SECRET"] != "" {
			store.ClientID = e.Variables["X_OAUTH_CLIENT_ID"]
			store.Callback = e.Variables["X_OAUTH_REDIRECT_URI"]
			if scopes, ok := e.Variables["X_OAUTH_SCOPES"]; ok {
				store.Scopes = &scopes
			}
		}
		return integrationstail.XAccount(store, e.Clock)
	})
}

func TestIntegrationWritesPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "integration-writes"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store, err := integrationsstore.New(e.Docs, e.Redis)
		if err != nil {
			t.Fatal(err)
		}
		return integrations.Writes(store, e.Clock)
	})
}

func taskIntegrationCase(id string) bool {
	if strings.HasPrefix(id, "task-callback-") || strings.HasPrefix(id, "integration-callback-") || strings.HasPrefix(id, "integration-url-") {
		return true
	}
	if strings.HasPrefix(id, "task-asana-") || strings.HasPrefix(id, "task-clickup-") || strings.HasPrefix(id, "task-provider-") {
		return true
	}
	return strings.HasPrefix(id, "task-oauth-") || strings.HasPrefix(id, "task-settings-") || strings.HasPrefix(id, "x-account-") || strings.HasPrefix(id, "integration-writes-")
}

// State keys contain a nonce, not the owner. Find the new binding even on
// errors and substitute only its nonce in the response and Redis key.
func oauthURLState(t *testing.T, got *httptest.ResponseRecorder, rdb *redisx.Client, uid, id string, after map[string]any) {
	t.Helper()
	const fixture = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
	prefix := "oauth_state:"
	if strings.HasPrefix(id, "x-account-") {
		prefix = "x_oauth_state:"
	}
	for key, entry := range ownerKeys(t.Context(), t, rdb, prefix) {
		value, ok := asObject(entry)["value"].(string)
		if !ok || !strings.HasPrefix(key, prefix) || namesOwner(key, uid) || !strings.Contains(value, uid) {
			continue
		}
		t.Cleanup(func() {
			if _, err := rdb.Del(context.WithoutCancel(t.Context()), key); err != nil {
				t.Error(err)
			}
		})
		token := strings.TrimPrefix(key, prefix)
		raw, err := base64.RawURLEncoding.Strict().DecodeString(token)
		if err != nil || len(raw) != 32 || token == fixture {
			t.Fatal("invalid OAuth state")
		}
		if _, exists := after[prefix+fixture]; exists {
			t.Fatal("multiple OAuth states issued")
		}
		if prefix == "x_oauth_state:" {
			normalizePKCE(t, got, asObject(entry), value)
		}
		after[prefix+fixture] = entry
		got.Body = bytes.NewBuffer(bytes.ReplaceAll(got.Body.Bytes(), []byte(token), []byte(fixture)))
	}
}

// A new sign-in gets an independent UUID4 in each runtime.
func taskConnectionID(t *testing.T, id, uid string, after map[string]any, want *outcome) {
	t.Helper()
	provider := "asana"
	if strings.HasPrefix(id, "task-callback-") {
		if strings.HasSuffix(id, "-retry") {
			return
		}
		for _, key := range []string{"asana", "clickup", "todoist", "google_tasks"} {
			if strings.HasPrefix(id, "task-callback-"+strings.ReplaceAll(key, "_", "-")+"-") {
				provider = key
			}
		}
		if _, exists := want.FirestoreAfter["users/"+uid+"/task_integrations/"+provider]; !exists {
			return
		}
	} else if !strings.HasPrefix(id, "task-settings-save-signin") && id != "task-settings-save-rotate" {
		return
	}
	path := "users/" + uid + "/task_integrations/" + provider
	if id == "task-callback-asana-one" || id == "task-settings-save-signin-access-only" {
		fields := asObject(asObject(after[path])["fields"])
		_, refresh := fields["refresh_token"]
		_, expiry := fields["expires_at"]
		if fields["access_token"] == nil || refresh || expiry {
			t.Fatal("first sign-in must store the access token without refresh_token or expires_at")
		}
	}
	field := func(docs map[string]any) map[string]any {
		return asObject(asObject(asObject(docs[path])["fields"])["connection_id"])
	}
	actual := field(after)
	got, ok := actual["stringValue"].(string)
	if !ok || !regexp.MustCompile(`^[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}$`).MatchString(got) {
		t.Fatalf("expected new connection id")
	}
	actual["stringValue"] = field(want.FirestoreAfter)["stringValue"]
}

// Compare the challenge derived from the verifier before normalizing both.
func normalizePKCE(t *testing.T, got *httptest.ResponseRecorder, entry map[string]any, value string) {
	t.Helper()
	fields := strings.Split(value, "\n")
	if len(fields) != 3 {
		t.Fatal("invalid X state")
	}
	codec := base64.RawURLEncoding.Strict()
	raw, err := codec.DecodeString(fields[1])
	if err != nil || len(raw) != 64 {
		t.Fatal("invalid verifier")
	}
	challenge := func(v string) []byte {
		sum := sha256.Sum256([]byte(v))
		return []byte(codec.EncodeToString(sum[:]))
	}
	fixture := codec.EncodeToString(make([]byte, 64))
	if !bytes.Contains(got.Body.Bytes(), challenge(fields[1])) || fixture == fields[1] {
		t.Fatal("invalid PKCE challenge")
	}
	got.Body = bytes.NewBuffer(bytes.ReplaceAll(got.Body.Bytes(), challenge(fields[1]), challenge(fixture)))
	fields[1] = fixture
	entry["value"] = strings.Join(fields, "\n")
}
