package mcpkeys

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"os"
	"path"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The emulator exercises the docstore global transaction contract on a collection
// allowed for global transactions. No production key collection is exposed.
const emulatorKeyCollection = "announcements"

type emulatorKeys struct {
	docs *docstore.Store
	gets atomic.Int64
}

func (s *emulatorKeys) FindByHash(ctx context.Context, hash string) (string, map[string]any, bool, error) {
	rows, err := s.docs.ScanCollection(ctx, docstore.GroupScan{
		Collection: emulatorKeyCollection, Limit: 1,
		Filters: []docstore.Filter{{Field: "hashed_key", Operator: "==", Value: hash}},
		Fields:  []string{"user_id", "app_id", "scopes", "explicit_scopes", "created_at"},
	})
	if err != nil || len(rows) == 0 {
		return "", nil, false, err
	}
	return path.Base(rows[0].Path), rows[0].Fields, true, nil
}

func (s *emulatorKeys) Transaction(ctx context.Context, fn func(KeyTx) error) error {
	return s.docs.Global(ctx, func(tx *docstore.GlobalTx) error {
		return fn(emulatorTx{owner: s, tx: tx})
	})
}

type emulatorTx struct {
	owner *emulatorKeys
	tx    *docstore.GlobalTx
}

func (t emulatorTx) Get(id string) (map[string]any, bool, error) {
	t.owner.gets.Add(1)
	ref, err := docstore.Doc(emulatorKeyCollection, id)
	if err != nil {
		return nil, false, err
	}
	var fields map[string]any
	found, err := t.tx.Get(ref, &fields)
	return fields, found, err
}

func (t emulatorTx) UpdateLastUsed(id string, at time.Time) error {
	ref, err := docstore.Doc(emulatorKeyCollection, id)
	if err != nil {
		return err
	}
	return t.tx.Update(ref, map[string]any{"last_used_at": at})
}

func TestFirestoreTouchAndRedisCache(t *testing.T) {
	t.Parallel()
	redis := redistest.Open(t, os.Getenv)
	fs := docstoretest.Open(t)
	store := &emulatorKeys{docs: fs.Store}
	now := time.Date(2026, 1, 1, 1, 2, 3, 0, time.UTC)
	auth := New(Config{Docs: store, Grants: FencedGrants{Docs: fs.Store}, Redis: redis, Clock: clock.Fixed{T: now}})
	ref := emulatorKeyCollection + "/" + id
	original := map[string]any{
		"id": id, "user_id": uid, "app_id": app, "hashed_key": digest,
		"scopes": []string{"goals.read"}, "explicit_scopes": true, "last_used_at": now.Add(-time.Hour),
		"name": "Claude Code (Omi app)", "unrelated": "kept",
	}
	setDoc(t, fs, ref, original)
	initial, refused := auth.Authenticate(t.Context(), authInput(bearer))
	if refused != nil || !initial.Key.Fresh || !initial.Key.Fill || initial.Principal.Scopes == nil {
		t.Fatalf("initial identity=%+v refusal=%v", initial, refused)
	}
	assertNoFill(t, redis, digest)
	// Change fields between auth and Touch to prove cache data comes from the transaction.
	changed := maps.Clone(original)
	changed["app_id"], changed["name"] = "renamed-app", "Comet (Omi app)"
	changed["scopes"] = []string{"action_items.read", "goals.read", "memories.read"}
	grant := map[string]any{
		"enabled": true, "scopes": []string{"memories.read"}, "default_read": true, "archive_read": false, "write": false,
	}
	setDoc(t, fs, "users/"+uid+"/memory_control/app_key_memory_grants", map[string]any{
		"grants": map[string]any{"mcp": map[string]any{"apps": map[string]any{
			"renamed-app": map[string]any{"keys": map[string]any{id: grant}},
		}}},
	})
	setDoc(t, fs, ref, changed)
	before := getDoc(t, fs, ref)
	if err := auth.Touch(t.Context(), makeCall(t, initial.Principal), initial.Key); err != nil {
		t.Fatal(err)
	}
	assertOnlyTimestamp(t, before, getDoc(t, fs, ref), now)
	const expected = `{"user_id": "uid-test-mcp", "scopes": ["action_items.read", "goals.read", "memories.read"], "key_id": "key-test-mcp", "app_id": "renamed-app", "memory_grant_seeded": true, "auth_context_version": 4, "agent": "perplexity"}`
	reply := command(t, redis, "GET", contextKey(digest))
	if reply.Str != expected || command(t, redis, "GET", legacyKey(digest)).Str != uid {
		t.Fatalf("cache=%q", reply.Str)
	}
	for _, key := range []string{contextKey(digest), legacyKey(digest)} {
		if ttl := command(t, redis, "TTL", key).Int; ttl < 3598 || ttl > 3600 {
			t.Errorf("TTL of %q = %d", key, ttl)
		}
	}
	hit, refused := auth.Authenticate(t.Context(), authInput(bearer))
	if refused != nil || hit.Key.Fresh || hit.Key.App != "renamed-app" || hit.Principal.Scopes == nil {
		t.Fatalf("cached identity=%+v refusal=%v", hit, refused)
	}
	if store.gets.Load() != 1 {
		t.Fatalf("transaction reads=%d", store.gets.Load())
	}
}

func TestTouchSkipFillAndDeletion(t *testing.T) {
	t.Parallel()
	redis := redistest.Open(t, os.Getenv)
	fs := docstoretest.Open(t)
	now := time.Date(2026, 1, 1, 1, 2, 3, 0, time.UTC)
	for _, tc := range []struct {
		name, field  string
		value        any
		fill, writes bool
		want         error
	}{
		{"first-use", "last_used_at", nil, true, false, nil},
		{"id-repair", "id", "wrong", true, false, nil},
		{"app-repair", "app_id", nil, true, false, nil},
		{"scope-repair", "scopes", []string{"unknown"}, true, false, nil},
		{"stale-grant", "scopes", []string{"memories.read"}, true, false, nil},
		{"cache-error", "", nil, false, true, nil},
		{"mismatched-tenant", "user_id", "another-user", true, false, mcprest.ErrKeyRevoked},
		{"mismatched-hash", "hashed_key", "wrong", true, false, mcprest.ErrKeyRevoked},
		{"deleted", "", nil, true, false, mcprest.ErrKeyRevoked},
		{"unknown-marker", "", nil, false, true, mcprest.ErrAuthUnavailable},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			store := &emulatorKeys{docs: fs.Store}
			auth := New(Config{Docs: store, Grants: FencedGrants{Docs: fs.Store}, Redis: redis, Clock: clock.Fixed{T: now}})
			key := mcprest.KeyRef{ID: "key-" + tc.name, App: app, Hash: "digest-" + tc.name, Fresh: true, Fill: tc.fill}
			doc := map[string]any{"id": key.ID, "user_id": uid, "app_id": app, "hashed_key": key.Hash,
				"explicit_scopes": true, "scopes": []string{"goals.read"}, "last_used_at": now.Add(-time.Hour)}
			ref := emulatorKeyCollection + "/" + key.ID
			if tc.field != "" {
				doc[tc.field] = tc.value
				if tc.field == "app_id" {
					delete(doc, tc.field)
				}
			}
			setDoc(t, fs, ref, doc)
			before := getDoc(t, fs, ref)
			if tc.name == "deleted" {
				if _, err := fs.Raw.Doc(ref).Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
			}
			if errors.Is(tc.want, mcprest.ErrAuthUnavailable) {
				command(t, redis, "SET", markerKey(key.Hash), "")
			}
			principal := apix.Principal{Tenant: uid, Class: apix.AuthMCPKey, Scopes: []string{"action_items.read"}}
			if err := auth.Touch(t.Context(), makeCall(t, principal), key); !errors.Is(err, tc.want) {
				t.Fatalf("touch=%v, want %v", err, tc.want)
			}
			if store.gets.Load() != 1 {
				t.Fatalf("existence reads=%d", store.gets.Load())
			}
			switch {
			case tc.name == "deleted":
				if fs.Exists(t, ref) {
					t.Fatal("deleted key reappeared")
				}
			case tc.writes:
				assertOnlyTimestamp(t, before, getDoc(t, fs, ref), now)
			default:
				if !maps.EqualFunc(before, getDoc(t, fs, ref), sameValue) {
					t.Fatalf("touched a document needing repair or first use")
				}
			}
			assertNoFill(t, redis, key.Hash)
		})
	}
}

func TestRedisRevocationWinsFill(t *testing.T) {
	t.Parallel()
	redis := redistest.Open(t, os.Getenv)
	fs := docstoretest.Open(t)
	store := &emulatorKeys{docs: fs.Store}
	key := mcprest.KeyRef{ID: "racing-key", App: app, Hash: "digest-racing-key", Fresh: true, Fill: true}
	now := time.Date(2026, 1, 1, 1, 2, 3, 0, time.UTC)
	setDoc(t, fs, emulatorKeyCollection+"/"+key.ID, map[string]any{
		"id": key.ID, "user_id": uid, "app_id": app, "hashed_key": key.Hash, "explicit_scopes": true,
		"scopes": []string{"goals.read"}, "last_used_at": now.Add(-time.Hour),
	})
	cache := beforeEval{run: redis, before: func(ctx context.Context) error {
		_, err := redis.Do(ctx, "SET", markerKey(key.Hash), "1")
		return err
	}}
	keys := New(Config{Docs: store, Grants: FencedGrants{Docs: fs.Store}, Redis: cache, Clock: clock.Fixed{T: now}})
	p := apix.Principal{Class: apix.AuthMCPKey, Tenant: uid}
	if err := keys.Touch(t.Context(), makeCall(t, p), key); !errors.Is(err, mcprest.ErrKeyRevoked) {
		t.Fatalf("touch=%v", err)
	}
	assertNoFill(t, redis, key.Hash)
}

type beforeEval struct {
	run    Redis
	before func(context.Context) error
}

func (r beforeEval) Do(ctx context.Context, args ...string) (redisx.Value, error) {
	if args[0] == "EVAL" {
		if err := r.before(ctx); err != nil {
			return redisx.Value{}, err
		}
	}
	return r.run.Do(ctx, args...)
}

func makeCall(t *testing.T, p apix.Principal) apix.Call {
	t.Helper()
	return apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: p})
}

func setDoc(t *testing.T, fs docstoretest.Bench, ref string, fields map[string]any) {
	t.Helper()
	if _, err := fs.Raw.Doc(ref).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func getDoc(t *testing.T, fs docstoretest.Bench, ref string) map[string]any {
	t.Helper()
	snap, err := fs.Raw.Doc(ref).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func command(t *testing.T, redis Redis, args ...string) redisx.Value {
	t.Helper()
	value, err := redis.Do(t.Context(), args...)
	if err != nil {
		t.Fatal(err)
	}
	return value
}

func assertNoFill(t *testing.T, redis Redis, hash string) {
	t.Helper()
	if !command(t, redis, "GET", contextKey(hash)).Nil || !command(t, redis, "GET", legacyKey(hash)).Nil {
		t.Fatalf("positive cache exists for %s", hash)
	}
}

func assertOnlyTimestamp(t *testing.T, before, after map[string]any, want time.Time) {
	t.Helper()
	before["last_used_at"] = want
	if !maps.EqualFunc(before, after, sameValue) {
		t.Fatalf("touch changed more than last_used_at\n before=%+v\n after=%+v", before, after)
	}
}

func sameValue(a, b any) bool {
	return fmt.Sprintf("%#v", a) == fmt.Sprintf("%#v", b)
}

func TestRedisContextDecoding(t *testing.T) {
	valid := cacheJSON(uid, id, app, "manual_key", []string{"goals.read"})
	t.Parallel()
	redis := redistest.Open(t, os.Getenv)
	auth := New(Config{Redis: redis})
	for _, tc := range []struct {
		raw, legacy string
		fill        bool
	}{
		{"", uid, true}, {"", "\xff", false}, {valid[:1] + "\"extra\":\"\xff\"," + valid[1:], uid, false},
	} {
		command(t, redis, "SET", contextKey("context-decoding"), tc.raw)
		command(t, redis, "SET", legacyKey("context-decoding"), tc.legacy)
		if got, fill := auth.cached(t.Context(), "context-decoding"); got.Key.ID != "" || fill != tc.fill {
			t.Errorf("cache hit=%v fill=%v want miss fill=%v", got.Key.ID != "", fill, tc.fill)
		}
	}
}
