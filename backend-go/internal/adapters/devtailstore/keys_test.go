package devtailstore

import (
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"strings"
	"testing"
)

func TestCredentialLifecycle(t *testing.T) {
	f := openFixture(t)
	created := f.request(t, create, keys, `{"name":" read "}`, 200)
	secret := strings.TrimPrefix(text(created["key"]), "omi_dev_")
	id := text(created["id"])
	path := "dev_api_keys/" + id
	stored := f.get(t, path)
	sum := sha256.Sum256([]byte(secret))
	hash := hex.EncodeToString(sum[:])
	if len(secret) != 32 || stored["hashed_key"] != hash || created["hashed_key"] != nil || strings.Contains(render(stored), secret) {
		t.Fatal("incorrect credential storage")
	}
	if created["name"] != "read" || created["key_prefix"] != "omi_dev_"+secret[:4]+"..."+secret[28:] {
		t.Fatal("unexpected metadata")
	}
	if strings.Contains(render(stored), "write") || strings.Contains(render(stored), "people:read") {
		t.Fatal("overbroad defaults")
	}
	second := f.memoryKey(t)
	grants := "users/" + owner + "/memory_control/app_key_memory_grants"
	if len(grantKeys(f.get(t, grants))) != 2 {
		t.Fatal("grant clobbered")
	}
	cache := "dev_api_key:" + hash
	if _, err := f.s.Redis.Do(t.Context(), "SET", cache, "cached"); err != nil {
		t.Fatal(err)
	}
	f.user = "another-owner"
	f.request(t, remove, keys+"/"+id, "", 204)
	if !f.b.Exists(t, path) {
		t.Fatal("foreign revoke")
	}
	f.user = owner
	f.request(t, remove, keys+"/"+id, "", 204)
	f.request(t, remove, keys+"/"+id, "", 204)
	if f.b.Exists(t, path) || grantKeys(f.get(t, grants))[second] == nil || grantKeys(f.get(t, grants))[id] != nil {
		t.Fatal("incorrect durable removal")
	}
	if _, ok, err := f.s.Redis.Get(t.Context(), cache); err != nil || ok {
		t.Fatal("positive cache remains")
	}
	marker := "api_key:revoked:dev:" + hash
	if v, ok, err := f.s.Redis.Get(t.Context(), marker); err != nil || !ok || v != "1" {
		t.Fatal("missing deny fence")
	}
	if ttl, err := f.s.Redis.Do(t.Context(), "TTL", marker); err != nil || ttl.Int != -1 {
		t.Fatal("expiring deny marker")
	}
}

func TestRefusedRevocation(t *testing.T) {
	f := openFixture(t)
	id := f.memoryKey(t)
	f.s.Redis = nil
	f.request(t, remove, keys+"/"+id, "", 503)
	if !f.b.Exists(t, "dev_api_keys/"+id) {
		t.Fatal("lost credential on failure")
	}
}

func TestScopeAndValidation(t *testing.T) {
	f := openFixture(t)
	f.memoryKey(t)
	f.principal.Scopes = []string{"memories:read"}
	f.request(t, create, memories, `{"content":"refuse"}`, 403)
	f.request(t, create, actions, `{"description":"refuse"}`, 403)
	f.request(t, http.MethodGet, memories+"/search?query=a", "", 200)
	f.principal.Scopes = []string{}
	f.request(t, http.MethodGet, memories+"/search?query=a", "", 403)
	f.request(t, create, keys, `{"name":"bad","scopes":["all"]}`, 400)
	f.request(t, create, keys, `{"name":" "}`, 422)
	f.request(t, create, keys, `{"name":"omi_dev_0123456789abcdef0123456789abcdef"}`, 422)
	f.request(t, create, actions+"/batch", `{"action_items":[{"description":"valid"},{"description":" "}]}`, 422)
	f.request(t, http.MethodPatch, goalPath+"/x/progress?current_value=NaN", "", 422)
	f.request(t, http.MethodGet, memories+"/search?query=x&limit=21", "", 422)
}
