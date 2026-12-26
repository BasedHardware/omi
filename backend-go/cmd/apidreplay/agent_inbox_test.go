package apidreplay

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/inboxwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestAgentInbox(t *testing.T) {
	replay(t, "testdata/agent-inbox", func(_ *testing.T, e env) apix.Unit {
		store := voiceproxystore.AgentInbox{Docs: e.Docs, Clock: e.Clock, Codec: crypt.New("apidreplay-secret-0123456789abcdef0123")}
		return voiceproxy.AgentRoutes(store, inboxwire.Key, &inboxwire.Wake{Redis: e.Redis})
	})
}

const activitySince = "feature_activity:markers_since"

func inboxKeys(t *testing.T, rdb *redisx.Client, uid string, wake [][2]string) []string {
	t.Helper()
	hash := hashHex("0123456789abcdef0123456789abcdef")
	keys := []string{"mcp_api_key:" + hash, "mcp_api_key_auth:" + hash}
	for _, k := range keys {
		if _, found, err := rdb.Get(t.Context(), k); err != nil || found {
			t.Fatalf("expected an isolated replay server for %s: %v", k, err)
		}
	}
	if wake != nil {
		stream := "chat:voice-inbox:" + hashHex(uid+":inbox-test-key")
		keys = append(keys, stream)
		for _, row := range wake {
			if _, err := rdb.Do(t.Context(), "XADD", stream, row[0], "id", row[1]); err != nil {
				t.Fatal(err)
			}
		}
		if len(wake) > 0 {
			if _, err := rdb.Do(t.Context(), "EXPIRE", stream, "30"); err != nil {
				t.Fatal(err)
			}
		}
	}
	t.Cleanup(func() {
		if _, err := rdb.Del(context.WithoutCancel(t.Context()), keys...); err != nil {
			t.Error(err)
		}
	})
	return append(keys, activitySince)
}

// Other MCP tests can share Redis. An existing SET NX marker must not change.
func inboxMarker(t *testing.T, rdb *redisx.Client, before map[string]any, want *outcome) {
	t.Helper()
	if _, ok := before[activitySince]; ok {
		delete(want.RedisChanged, activitySince)
		return
	}
	if value, ok := asObject(want.RedisChanged[activitySince])["value"].(string); ok {
		t.Cleanup(func() {
			const clearOwn = "if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0"
			if _, err := rdb.Do(context.WithoutCancel(t.Context()), "EVAL", clearOwn, "1", activitySince, value); err != nil {
				t.Error(err)
			}
		})
	}
}

func checkInboxFence(t *testing.T, c parityCase) {
	t.Helper()
	switch c.ID {
	case "agent-inbox-deleting", "agent-inbox-ack-deleting", "agent-inbox-config-deleting":
		want := *c.Then
		want.FirestoreAfter = map[string]any{}
		want.RedisChanged = map[string]any{}
		if want.Status != 403 || !same(t, c.ExpectGo, want) {
			t.Fatal("expected the same refusal without writes")
		}
	default:
		if c.ExpectGo != nil {
			t.Fatal("unexpected inbox override")
		}
	}
}

func wakeRows(t *testing.T, rdb *redisx.Client, key string) any {
	t.Helper()
	rows, err := rdb.Do(t.Context(), "XRANGE", key, "-", "+")
	if err != nil {
		t.Fatal(err)
	}
	result := make([]any, 0, len(rows.Items))
	for _, row := range rows.Items {
		if len(row.Items) != 2 || len(row.Items[1].Items) != 2 {
			t.Fatal("invalid wake record")
		}
		pair := row.Items[1].Items
		result = append(result, []any{row.Items[0].Str, map[string]string{pair[0].Str: pair[1].Str}})
	}
	return result
}
