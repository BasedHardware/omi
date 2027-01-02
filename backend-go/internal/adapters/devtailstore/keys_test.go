package devtailstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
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

func TestKeyWrites(t *testing.T) {
	f := openFixture(t)
	var events []string
	u := devtail.KeyWrites(f.s, []string{"memories.read"}, []string{"memories.read", "people.cleanup"}, []string{"memories.read"}, func(_ context.Context, c apix.Call, name string) { events = append(events, c.Tenant()+":"+name) })
	f.h = apitest.Open(t, u, apitest.Deps{Gate: gate{f.b.Store}, Limiter: apitest.Unlimited{}}).Handler()
	const path = "/v1/mcp/keys"
	f.request(t, create, path, `{"name":"test","scopes":[]}`, 400)
	f.request(t, create, path, `{"name":"test","unclaimed_ttl_seconds":299}`, 422)
	f.request(t, create, path, `{"name":"test","scopes":[123]}`, 422)
	dev := f.request(t, create, keys, `{"name":"test","scopes":[]}`, 200)
	f.request(t, remove, keys+"/"+text(dev["id"]), "", 204)
	defaultKey := f.request(t, create, path, `{"name":"default","scopes":null,"unclaimed_ttl_seconds":"86400"}`, 200)
	defaultID := text(defaultKey["id"])
	data := f.get(t, "mcp_api_keys/"+defaultID)
	if data["explicit_scopes"] != nil || data["unclaimed_expires_at"] != f.s.Clock.Now().Add(24*time.Hour) || render(doc{"s": data["scopes"]}) != `{"s":["memories.read"]}` {
		t.Fatal("incorrect MCP defaults")
	}
	redis := f.s.Redis
	f.s.Redis = nil
	f.request(t, remove, path+"/"+defaultID, "", 503)
	f.s.Redis = redis
	if !f.b.Exists(t, "mcp_api_keys/"+defaultID) {
		t.Fatal("lost MCP key on Redis failure")
	}
	d := f.request(t, create, path, `{"name":" agent ","scopes":["people.cleanup","memories.read","memories.read"],"unclaimed_ttl_seconds":300}`, 200)
	id := text(d["id"])
	secret := strings.TrimPrefix(text(d["key"]), "omi_mcp_")
	sum := sha256.Sum256([]byte(secret))
	hash := hex.EncodeToString(sum[:])
	stored := f.get(t, "mcp_api_keys/"+id)
	if len(secret) != 32 || stored["hashed_key"] != hash || stored["explicit_scopes"] != true || stored["unclaimed_expires_at"] != f.s.Clock.Now().Add(300*time.Second) || strings.Contains(render(stored), secret) {
		t.Fatal("invalid stored credential")
	}
	if d["name"] != "agent" || d["app_id"] != "mcp-api" || d["connector_access"] == nil || len(d) != 10 || render(doc{"s": d["scopes"]}) != `{"s":["memories.read","people.cleanup"]}` {
		t.Fatal("invalid projection")
	}
	grants := "users/" + owner + "/memory_control/app_key_memory_grants"
	grant := func() doc { return nested(f.get(t, grants), "grants", "mcp", "apps", "mcp-api", "keys", id) }
	if grant()["default_read"] != true || grant()["write"] != false {
		t.Fatal("wrong grant")
	}
	cache, auth := "mcp_api_key:"+hash, "mcp_api_key_auth:"+hash
	if _, err := f.s.Redis.Do(t.Context(), "MSET", cache, "old", auth, "old"); err != nil {
		t.Fatal(err)
	}
	f.request(t, remove, path+"/"+id, "", 204)
	if count, err := f.s.Redis.Do(t.Context(), "EXISTS", cache, auth); err != nil || count.Int != 0 || grant() != nil || f.b.Exists(t, "mcp_api_keys/"+id) {
		t.Fatal("incomplete revocation")
	}
	if ttl, err := f.s.Redis.Do(t.Context(), "TTL", "api_key:revoked:mcp:"+hash); err != nil || ttl.Int != -1 {
		t.Fatal("missing permanent fence")
	}
	if _, err := f.b.Raw.Doc("account_deletions/"+owner).Set(t.Context(), doc{"wipe_status": "pending"}); err != nil {
		t.Fatal(err)
	}
	f.request(t, create, path, `{"name":"blocked"}`, 403)
	f.request(t, remove, keys+"/missing", "", 403)
	if !slices.Equal(events, []string{owner + ":default", owner + ":agent"}) {
		t.Fatalf("MCP creation events = %v", events)
	}
}
