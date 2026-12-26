package mcpkeys

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	bearer = "Bearer omi_mcp_0123456789abcdef0123456789abcdef"
	digest = "3eb1bd439947eb762998e566ccc2e099c791118b2f40579cc4f7da2b5061b7f9"
	uid    = "uid-test-mcp"
	id     = "key-test-mcp"
	app    = "claude-code"
)

type redisReply struct {
	key   string
	value redisx.Value
	err   error
}

type scriptRedis struct {
	t    *testing.T
	next []redisReply
}

func (r *scriptRedis) Do(_ context.Context, args ...string) (redisx.Value, error) {
	r.t.Helper()
	if len(r.next) == 0 || len(args) != 2 || args[0] != "GET" || args[1] != r.next[0].key {
		r.t.Fatalf("unexpected Redis command %#v, %d replies remain", args, len(r.next))
	}
	reply := r.next[0]
	r.next = r.next[1:]
	return reply.value, reply.err
}

type authDocuments struct {
	t       *testing.T
	fields  map[string]any
	findErr error
	reads   int
}

func (d *authDocuments) FindByHash(ctx context.Context, hash string) (string, map[string]any, bool, error) {
	d.t.Helper()
	d.reads++
	deadline, ok := ctx.Deadline()
	if hash != digest || !ok || time.Until(deadline) > 5*time.Second {
		d.t.Fatalf("bad lookup hash or deadline: %s %v", hash, deadline)
	}
	return id, d.fields, d.fields != nil, d.findErr
}

func (d *authDocuments) Transaction(context.Context, func(KeyTx) error) error {
	d.t.Fatal("authentication wrote to Firestore")
	return errors.New("unexpected write")
}

func authInput(header string) apix.Input {
	return apix.Input{Header: func(string) string { return header }}
}

func stringReply(key, value string) redisReply {
	return redisReply{key: key, value: redisx.Value{Str: value}}
}

func missing(key string) redisReply { return redisReply{key: key, value: redisx.Value{Nil: true}} }

func TestAuthentication(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name        string
		cached      string
		explicit    bool
		scopes      any
		want        []string
		fresh, fill bool
	}{
		{"cache", cacheJSON(uid, id, app, "manual_key", []string{"goals.read"}), false, nil, []string{"goals.read"}, false, true},
		{"explicit", "", true, []any{"goals.read", "action_items.read", "goals.read", "unrecognized", 1}, []string{"action_items.read", "goals.read"}, true, true},
		{"explicit-empty", "", true, []any{}, []string{}, true, true},
		{"default", "", false, nil, defaultScopes(), true, true},
		{"opt-in", `{"auth_context_version":2}`, false, []any{"people.cleanup"}, append(defaultScopes()[:7], "people.cleanup", "people.read", "people.rename", "screen_activity.read"), true, true},
		{"cache-error", "{", true, []any{"goals.read"}, []string{"goals.read"}, true, false},
		{"cache-non-object", "[]", true, []any{"goals.read"}, []string{"goals.read"}, true, false},
		{"cache-empty-scopes", cacheJSON(uid, id, app, "manual_key", []string{}), true, []any{true}, []string{}, true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replies := []redisReply{missing(markerKey(digest))}
			if tc.cached != "" {
				replies = append(replies, stringReply(contextKey(digest), tc.cached))
			} else {
				replies = append(replies, missing(contextKey(digest)), stringReply(legacyKey(digest), uid))
			}
			replies = append(replies, missing(markerKey(digest)))
			cache := &scriptRedis{t: t, next: replies}
			docs := &authDocuments{t: t, fields: map[string]any{"user_id": uid, "app_id": app, "explicit_scopes": tc.explicit, "scopes": tc.scopes}}
			got, refused := New(Config{Docs: docs, Redis: cache}).Authenticate(t.Context(), authInput(bearer))
			if refused != nil || got.Principal.Scopes == nil || !slices.Equal(got.Principal.Scopes, tc.want) ||
				got.Principal.Tenant != uid || got.Principal.Class != apix.AuthMCPKey || got.Principal.RateKey != "mcp:"+uid+":"+app+":"+id ||
				got.Key.ID != id || got.Key.Hash != digest || got.Key.App != app || got.Key.Fresh != tc.fresh || got.Key.Fill != tc.fill ||
				tc.fresh != (docs.reads == 1) || len(cache.next) != 0 {
				t.Fatalf("identity=%+v refusal=%v reads=%d remaining=%d", got, refused, docs.reads, len(cache.next))
			}
		})
	}
}

func TestRevocationCheckpoints(t *testing.T) {
	t.Parallel()
	marker := markerKey(digest)
	redisKey := contextKey(digest)
	cache := stringReply(redisKey, cacheJSON(uid, id, app, "manual_key", []string{"goals.read"}))
	invalid := redisReply{key: marker, value: redisx.Value{Int: 7}}
	outage := redisReply{key: marker, err: errors.New("timeout")}
	deny := stringReply(marker, "1")
	absent := missing(marker)
	for _, tc := range []struct {
		name          string
		replies       []redisReply
		found         bool
		findErr       error
		status, reads int
	}{
		{"already-revoked", []redisReply{deny}, false, nil, 401, 0},
		{"cache-revoked", []redisReply{absent, cache, deny}, true, nil, 401, 0},
		{"first-unknown", []redisReply{invalid, absent}, true, nil, 503, 1},
		{"redis-error", []redisReply{outage, absent}, true, nil, 503, 1},
		{"cache-recheck-unknown", []redisReply{absent, cache, invalid, absent}, true, nil, 503, 1},
		{"firestore-recheck-unknown", []redisReply{absent, stringReply(redisKey, "{}"), invalid}, true, nil, 503, 1},
		{"firestore-recheck-revoked", []redisReply{absent, stringReply(redisKey, "{"), deny}, true, nil, 401, 1},
		{"missing", []redisReply{absent, stringReply(redisKey, "{}")}, false, nil, 401, 1},
		{"unknown-no-document", []redisReply{invalid}, false, nil, 401, 1},
		{"lookup-outage", []redisReply{invalid}, false, errors.New("unavailable"), 503, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			docs := &authDocuments{t: t, findErr: tc.findErr}
			if tc.found {
				docs.fields = map[string]any{"user_id": uid, "app_id": app}
			}
			redis := &scriptRedis{t: t, next: tc.replies}
			got, refused := New(Config{Docs: docs, Redis: redis}).Authenticate(t.Context(), authInput(bearer))
			if refused == nil || refused.Status != tc.status || docs.reads != tc.reads || len(redis.next) != 0 || got.Key.ID != "" {
				t.Fatalf("identity=%v refused=%v reads=%d remaining=%d", got, refused, docs.reads, len(redis.next))
			}
			if tc.status == 503 && (refused.Reason != apix.ReasonAuthUnavailable || refused.Header["Retry-After"] != "1") {
				t.Fatalf("incorrect D5 response: %v", refused)
			}
		})
	}
}

func TestBadCredentials(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct{ header, detail string }{
		{"", "Missing or invalid"}, {"bearer " + bearer[7:], "Missing or invalid"},
		{"Bearer omi_dev_foo", "Developer API keys"},
		{"Bearer firebase", "Malformed MCP API key"},
		{bearer + "x", "Malformed MCP API key"}, {strings.ToUpper(bearer[:7]) + bearer[7:], "Missing or invalid"},
	} {
		_, refused := New(Config{Redis: &scriptRedis{t: t}}).Authenticate(t.Context(), authInput(tc.header))
		if refused == nil || refused.Status != 401 || !strings.Contains(refusedDetail(refused), tc.detail) {
			t.Fatalf("refusal: %v", refused)
		}
	}
}

func refusedDetail(refused *apix.Error) string {
	text, ok := refused.Detail.(string)
	if ok {
		return text
	}
	return ""
}

func TestStoredIdentityFields(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		user, app any
		missing   bool
		want      string
	}{
		{uid, nil, true, "mcp-api"}, {uid, nil, false, ""}, {uid, "a" + strings.Repeat("_", 127), false, "a" + strings.Repeat("_", 127)},
		{uid, strings.Repeat("a", 129), false, ""}, {uid, "bad.name", false, ""}, {uid + "\x1c", app, false, ""},
		{uid + " ", app, false, ""}, {nil, app, false, ""}, {uid, "", false, ""},
	} {
		fields := map[string]any{"user_id": tc.user, "app_id": tc.app}
		if tc.missing {
			delete(fields, "app_id")
		}
		redis := &scriptRedis{t: t, next: []redisReply{missing(markerKey(digest)), stringReply(contextKey(digest), "{}"), missing(markerKey(digest))}}
		got, refused := New(Config{Docs: &authDocuments{t: t, fields: fields}, Redis: redis}).Authenticate(t.Context(), authInput(bearer))
		if tc.want == "" {
			if refused == nil || refused.Status != 401 {
				t.Errorf("expected invalid metadata refusal, got %v", refused)
			}
		} else if refused != nil || got.Key.App != tc.want || got.Principal.RateKey != "mcp:"+uid+":"+tc.want+":"+id {
			t.Errorf("incorrect app identity: %+v %v", got, refused)
		}
	}
}

func TestLegacyReadOnlyCutover(t *testing.T) {
	cutoff := time.Date(2026, 12, 14, 0, 0, 0, 0, time.UTC)
	old := cutoff.Add(-time.Second)
	preset := []string{"conversations.read", "memories.read", "action_items.read", "goals.read"}
	for _, tc := range []struct {
		date     any
		raw      []string
		upgraded bool
	}{
		{old, preset, true}, {cutoff, preset, false}, {nil, preset, false}, {old, preset[:1], false},
		{old, append(slices.Clone(preset), "memories.write"), false},
		{old, append(slices.Clone(preset), "people.cleanup"), false},
		{old, append(slices.Clone(preset), "invalid"), false},
	} {
		got := effectiveScopes(map[string]any{"explicit_scopes": true, "scopes": tc.raw, "created_at": tc.date})
		want := normalizeScopes(tc.raw, true)
		if tc.upgraded {
			want = []string{"action_items.read", "chat.read", "conversations.read", "goals.read", "memories.read", "people.read", "screen_activity.read"}
		}
		if !slices.Equal(got, want) {
			t.Fatalf("got %v want %v", got, want)
		}
	}
}
