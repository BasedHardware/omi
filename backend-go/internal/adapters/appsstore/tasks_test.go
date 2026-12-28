package appsstore_test

import (
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"net/url"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestIntegrationTasksOfEarlyRecording(t *testing.T) {
	b := open(t)
	uid, id := b.uid("viewer"), b.id("integration")
	hash := sha256.Sum256([]byte("sample"))
	b.put("plugins_data", id, map[string]any{"uid": b.uid("creator"), "approved": true, "external_integration": map[string]any{"actions": []any{map[string]any{"action": "read_tasks"}}}})
	b.put("plugins_data", id, map[string]any{"hashed": hex.EncodeToString(hash[:])}, "api_keys", "key")
	b.put("users", uid, map[string]any{"completed": false, "description": "test", "conversation_id": "source"}, "action_items", "one")
	key := "users:" + uid + ":enabled_plugins"
	b.do("SADD", key, id)
	t.Cleanup(func() { b.do("DEL", key) })
	auth := appsstore.AppAuth{Store: b.store}
	h := http.Header{"Authorization": {"Bearer sk_sample"}}
	q := url.Values{"uid": {uid}, "conversation_id": {"source"}}
	in := apix.Input{Method: http.MethodGet, URLPath: "/v2/integrations/" + id + "/tasks", Path: func(string) string { return id }, Header: h.Get, Query: func(k string) []string { return q[k] }}
	for _, want := range []int{1, 0} {
		if want == 0 {
			b.put("users", uid, map[string]any{"pre_pairing_quarantined": true}, "conversations", "source")
		}
		ctx := appsstore.AppContext(t.Context())
		principal, denied := auth.Authenticate(ctx, apix.AuthDevAPIKey, in)
		if denied != nil || principal.Tenant != uid {
			t.Fatalf("authentication: %v", denied)
		}
		rows, err := b.store.Tasks(ctx, b.call(uid))
		if err != nil || len(rows) != want {
			t.Fatalf("got %d tasks, want %d: %v", len(rows), want, err)
		}
		if _, err := b.store.Tasks(ctx, b.call(b.uid("another"))); err == nil {
			t.Fatal("page must belong to the verified viewer")
		}
	}
}
