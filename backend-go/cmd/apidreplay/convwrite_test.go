package apidreplay

import (
	"context"
	"strings"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestConversationActionsPython(t *testing.T) {
	replay(t, unpackCases(t, "convwrite"), func(_ *testing.T, e env) apix.Unit {
		s := livepoll.New(e.Docs, e.Redis, e.Clock, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), func(k string) (string, bool) { v, ok := e.Variables[k]; return v, ok })
		if origin := e.Variables["FIREBASE_AUTH_EMULATOR_HOST"]; origin != "" {
			s.WithOwnerLookup("demo-owner", origin)
		}
		s.History = func(context.Context, apix.Call) (string, bool) { return e.HistoryRule, e.HistoryRule != "" }
		s.WithIndex(e.Variables["TYPESENSE_HOST"], "local-parity", e.Variables["TYPESENSE_CONVERSATION_INDEX_WRITES"], "")
		s.Experiment = func(_ context.Context, _ apix.Call, name string) bool {
			return name == e.Variables["OMI_RELIABILITY_EXPERIMENTS"]
		}
		return convwrite.Actions(s)
	})
}

// Only these four capped-plan cases differ. Keep Python's read ceiling even
// when Go must refuse a request that would have healed and edited the note.
func actionWrites(t *testing.T, c parityCase) int {
	t.Helper()
	var pythonStatus int
	switch c.ID {
	case "convwrite-title-allowance-below":
		pythonStatus = 200
	case "convwrite-title-allowance-at", "convwrite-title-allowance-above", "convwrite-title-allowance-own-key":
		pythonStatus = 402
	default:
		if c.ExpectGo != nil {
			t.Fatal("unexpected conversation action exception")
		}
		return c.Then.Cost.Writes
	}
	want := c.ExpectGo
	if c.Then.Status != pythonStatus || want == nil || want.Status != 503 ||
		want.Cost.Writes != 0 || len(want.FirestoreAfter) != 0 || len(want.RedisChanged) != 0 {
		t.Fatal("expected a capped plan refusal without writes")
	}
	return 0
}

func checkSignals(t *testing.T, ctx context.Context, rdb *redisx.Client, uid string, after, want map[string]any) {
	t.Helper()
	publicHint(t, ctx, rdb, uid, after)
	key := "people_stats:v1:" + uid + ":generation"
	for _, m := range []map[string]any{after, want} {
		if entry, ok := m[key].(map[string]any); ok {
			v, ok := entry["value"].(string)
			if !ok {
				t.Fatal("generation is not a string")
			}
			if id, parseErr := uuid.Parse(v); parseErr != nil || id.Version() != 4 {
				t.Errorf("invalid generation: %q", v)
			}
			entry["value"] = "<uuid>"
		}
	}
}

// Share hints live in one global set. Inspect and clean up only this replay's member.
func publicHint(t *testing.T, ctx context.Context, rdb *redisx.Client, uid string, state map[string]any) {
	t.Helper()
	member, err := rdb.Do(ctx, "SISMEMBER", "public-memories", "note-"+uid)
	if err != nil {
		t.Fatal(err)
	}
	if member.Int == 1 {
		ttl, err := rdb.Do(ctx, "TTL", "public-memories")
		if err != nil {
			t.Fatal(err)
		}
		state["public-memories"] = map[string]any{"type": "set", "ttl": ttl.Int, "value": []string{"note-" + uid}}
	}
}

// Match generated revisions by kind and cardinality, never by random bytes.
func actionTokens(t *testing.T, id string, v any) any {
	t.Helper()
	if !strings.HasPrefix(id, "convwrite-") {
		return v
	}
	seen := map[string]bool{}
	for path, doc := range asObject(v) {
		var key string
		switch {
		case strings.Contains(path, "/conversations/"):
			key = "home_source_version"
		case strings.HasPrefix(path, "conversation_search_index_jobs/"):
			key = "requested_revision"
		case strings.HasSuffix(path, "/episode_links/home_feed_control"):
			key = "generation"
		default:
			continue
		}
		fields := asObject(asObject(doc)["fields"])
		if raw, ok := fields[key]; ok {
			value, isString := asObject(raw)["stringValue"].(string)
			parsed, err := uuid.Parse(value)
			if !isString || err != nil || len(value) != 32 || parsed.Version() != 4 || parsed.Variant() != uuid.RFC4122 || seen[value] {
				t.Errorf("invalid or reused %s: %q", key, value)
			}
			seen[value] = true
			fields[key] = map[string]any{"stringValue": "<revision>"}
		}
	}
	return v
}
