package devapistore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type commandProbe struct {
	*redisx.Client
	gets, fills, markers atomic.Int32
	before               func(context.Context, string)
	// fault fails the command as a refused connection would.
	fault func(args []string) bool
}

func (p *commandProbe) Do(ctx context.Context, args ...string) (redisx.Value, error) {
	switch args[0] {
	case "GET":
		p.gets.Add(1)
		if strings.HasPrefix(args[1], "api_key:revoked:dev:") {
			p.markers.Add(1)
		}
	case "EVAL":
		p.fills.Add(1)
	}
	if p.before != nil {
		p.before(ctx, args[0])
	}
	if p.fault != nil && p.fault(args) {
		return redisx.Value{}, errors.New("dial tcp: connection refused")
	}
	return p.Client.Do(ctx, args...)
}

type authBench struct {
	store       docstoretest.Bench
	probe       *commandProbe
	auth        *Authenticator
	now         time.Time
	queries     atomic.Int32
	touches     atomic.Int32
	token, hash string
}

func openAuth(t *testing.T) *authBench {
	t.Helper()
	redis := &commandProbe{Client: redistest.Open(t, os.Getenv)}
	fs := docstoretest.Open(t)
	raw := redistest.Unique(t, "") + redistest.Unique(t, "")
	sum := sha256.Sum256([]byte(raw))
	b := &authBench{
		store: fs, probe: redis, token: prefix + raw, hash: hex.EncodeToString(sum[:]),
		now: time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC),
	}
	t.Cleanup(func() {
		if _, err := redis.Client.Do(context.Background(), "DEL", markerKey(b.hash), contextKey(b.hash)); err != nil {
			t.Error(err)
		}
	})
	var err error
	b.auth, err = NewAuthenticator(fs.Store, Cache{client: redis}, clock.Fixed{T: b.now}, b.touch)
	if err != nil {
		t.Fatal(err)
	}
	b.auth.scan = func(ctx context.Context, digest string) ([]docstore.ScanRow, error) {
		b.queries.Add(1)
		return fs.Store.LookupDeveloperGrant(ctx, digest)
	}
	return b
}

func (b *authBench) touch(ctx context.Context, owner, id string, at time.Time) error {
	b.touches.Add(1)
	return b.store.Store.TouchDeveloperCredential(ctx, owner, id, at)
}

func (b *authBench) seed(t *testing.T, present bool, value any) {
	t.Helper()
	fields := map[string]any{"user_id": "uid-test-owner", "hashed_key": b.hash, "name": "fixture"}
	if present {
		fields["scopes"] = value
	}
	if _, err := b.store.Raw.Doc("dev_api_keys/key-1").Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func (b *authBench) authenticate(ctx context.Context) (apix.Principal, *apix.Error) {
	return b.auth.Authenticate(ctx, apix.AuthDevAPIKey, apix.Input{Header: func(string) string {
		return "Bearer " + b.token
	}})
}

func (b *authBench) expectCost(t *testing.T, gets, fills, queries, updates int32) {
	t.Helper()
	got := [4]int32{b.probe.gets.Load(), b.probe.fills.Load(), b.queries.Load(), b.touches.Load()}
	if want := [4]int32{gets, fills, queries, updates}; want != got {
		t.Fatalf("GETs, fills, queries, updates = %v, want %v", got, want)
	}
}

func TestScopesFromFirestoreAndRedis(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name    string
		present bool
		raw     any
		want    []string
		valid   bool
	}{
		{name: "missing", want: nil, valid: true},
		{name: "null", present: true, want: nil, valid: true},
		{name: "empty", present: true, raw: []any{}, want: []string{}, valid: true},
		{name: "non-list", present: true, raw: "profile:read", want: []string{}},
		{name: "duplicate", present: true, raw: []any{"goals:read", "memories:read", "goals:read"},
			want: []string{"memories:read", "goals:read"}, valid: true},
		{name: "unknown and duplicate", present: true, raw: []any{"goals:read", "unknown", "memories:read", "goals:read"},
			want: []string{"memories:read", "goals:read"}},
	}
	for _, c := range cases {
		t.Run("firestore/"+c.name, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			b.seed(t, c.present, c.raw)
			principal, refusal := b.authenticate(t.Context())
			expectScopes(t, principal.Scopes, c.want, refusal)
			b.expectCost(t, 5, 1, 1, 1)
			snap, err := b.store.Raw.Doc("dev_api_keys/key-1").Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			if stamp := timestamp(snap.Data()["last_used_at"]); stamp == nil || !b.now.Equal(*stamp) {
				t.Fatalf("durable update missing: %v", err)
			}
			principal, refusal = b.authenticate(t.Context())
			expectScopes(t, principal.Scopes, c.want, refusal)
			b.expectCost(t, 9, 1, 1, 1)
		})
		t.Run("redis/"+c.name, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			fields := map[string]any{"user_id": "uid-test-owner", "key_id": "key-1", "app_id": appID, "auth_context_version": 1}
			if c.present {
				fields["scopes"] = c.raw
			}
			payload, err := json.Marshal(fields)
			if err != nil {
				t.Fatal(err)
			}
			decoded, valid := decodeCache(fields)
			expectScopes(t, decoded.Scopes, c.want, nil)
			if valid != c.valid {
				t.Fatalf("cache eligibility = %v, want %v", valid, c.valid)
			}
			if !c.valid {
				b.seed(t, true, []string{"action_items:read"})
			}
			do(t, b.probe.Client, "SET", contextKey(b.hash), string(payload))
			principal, refusal := b.authenticate(t.Context())
			if c.valid {
				expectScopes(t, principal.Scopes, c.want, refusal)
				b.expectCost(t, 4, 0, 0, 0)
			} else {
				expectScopes(t, principal.Scopes, []string{"action_items:read"}, refusal)
				b.expectCost(t, 5, 1, 1, 1)
			}
		})
	}
}

func expectScopes(t *testing.T, got, want []string, refusal *apix.Error) {
	t.Helper()
	if refusal != nil || (got == nil) != (want == nil) || !slices.Equal(got, want) {
		t.Fatalf("scopes = %#v, refusal = %v; want %#v", got, refusal, want)
	}
}

func do(t *testing.T, redis *redisx.Client, args ...string) redisx.Value {
	t.Helper()
	reply, err := redis.Do(t.Context(), args...)
	if err != nil {
		t.Fatal(err)
	}
	return reply
}

func TestMalformedKeysNeverReachEitherStore(t *testing.T) {
	t.Parallel()
	a := new(Authenticator)
	secret := strings.Repeat("a", 32)
	for _, header := range []string{"", "bearer " + prefix + secret, "Bearer " + prefix + secret + "\n",
		"Bearer " + prefix + strings.ToUpper(secret), "Bearer " + prefix + secret[:31], "Bearer " + prefix + secret + "a",
		"Bearer omi_mcp_" + secret, "Bearer  " + prefix + secret, "Bearer " + prefix + "abcd...1234"} {
		_, refusal := a.Authenticate(t.Context(), apix.AuthDevAPIKey, apix.Input{Header: func(string) string { return header }})
		if refusal == nil || refusal.Status != 401 || strings.Contains(refusal.Error(), secret) {
			t.Fatalf("malformed credential accepted: %v", refusal)
		}
	}
}

func TestRevocationAtAtomicFillAndFinalCheckpoint(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name         string
		atFill       bool
		marker       string
		expectStatus int
	}{
		{name: "revoked before fill", atFill: true, marker: "1", expectStatus: 401},
		{name: "revoked during update", marker: "1", expectStatus: 401},
		// Python reloads without the cache and Firestore decides (dev_api_key.py:331-332).
		{name: "unreadable final marker", marker: "", expectStatus: 0},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			b.seed(t, false, nil)
			if c.atFill {
				b.probe.before = func(_ context.Context, command string) {
					if command == "EVAL" {
						do(t, b.probe.Client, "SET", markerKey(b.hash), c.marker)
					}
				}
			} else {
				b.auth.touch = func(ctx context.Context, owner, id string, at time.Time) error {
					do(t, b.probe.Client, "SET", markerKey(b.hash), c.marker)
					return b.touch(ctx, owner, id, at)
				}
			}
			_, refusal := b.authenticate(t.Context())
			if c.expectStatus == 0 && refusal != nil || c.expectStatus != 0 && (refusal == nil || refusal.Status != c.expectStatus) {
				t.Fatalf("want %d, got %v", c.expectStatus, refusal)
			}
			if c.atFill && !do(t, b.probe.Client, "GET", contextKey(b.hash)).Nil {
				t.Fatal("fill restored a revoked credential")
			}
		})
	}
}

func TestRevocationBetweenWarmCacheReadAndAdmission(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, marker string
		status       int
		cost         [4]int32
	}{
		{"revoked", "1", 401, [4]int32{9, 1, 1, 1}},
		// Python reads Firestore without the cache after an unreadable marker (dev_api_key.py:264).
		{"unknown", "", 0, [4]int32{11, 1, 2, 2}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			b.seed(t, false, nil)
			if _, refusal := b.authenticate(t.Context()); refusal != nil {
				t.Fatal(refusal)
			}
			b.expectCost(t, 5, 1, 1, 1)
			b.probe.before = func(_ context.Context, command string) {
				if command == "GET" && b.probe.gets.Load() == 9 {
					do(t, b.probe.Client, "SET", markerKey(b.hash), tc.marker)
				}
			}
			_, refusal := b.authenticate(t.Context())
			if tc.status == 0 && refusal != nil || tc.status != 0 && (refusal == nil || refusal.Status != tc.status) {
				t.Fatalf("want %d from the cache-hit checkpoint, got %v", tc.status, refusal)
			}
			b.expectCost(t, tc.cost[0], tc.cost[1], tc.cost[2], tc.cost[3])
		})
	}
}

// A credential deleted after the lookup fails the stamp's exists precondition: 401, as
// Python's update raises NotFound, and the document is not recreated. Revoked the way
// delete_dev_key revokes (marker, then DEL, then the document), no positive entry survives.
func TestDisappearingCredentialCannotCompleteLookup(t *testing.T) {
	t.Parallel()
	b := openAuth(t)
	b.seed(t, false, nil)
	b.auth.touch = func(ctx context.Context, owner, id string, at time.Time) error {
		do(t, b.probe.Client, "SET", markerKey(b.hash), "1")
		do(t, b.probe.Client, "DEL", contextKey(b.hash))
		if _, err := b.store.Raw.Doc(devCollection + "/" + id).Delete(ctx); err != nil {
			return err
		}
		return b.touch(ctx, owner, id, at)
	}
	if _, refusal := b.authenticate(t.Context()); refusal == nil || refusal.Status != 401 {
		t.Fatalf("a disappearing credential completed admission: %v", refusal)
	}
	if !do(t, b.probe.Client, "GET", contextKey(b.hash)).Nil {
		t.Fatal("a revoked credential kept a positive cache entry")
	}
	if b.store.Exists(t, "dev_api_keys/key-1") {
		t.Fatal("update recreated the credential")
	}
	b.auth.touch = b.touch
	if _, refusal := b.authenticate(t.Context()); refusal == nil || refusal.Status != 401 {
		t.Fatalf("a revoked credential was admitted: %v", refusal)
	}
}

// D6. A miss fills, then stamps last_used_at alone, as Python fills first. The stamp writes
// no authorization field, so a document without id, app_id or scopes keeps them absent.
func TestStampWritesOnlyLastUsedAtAfterTheFill(t *testing.T) {
	t.Parallel()
	b := openAuth(t)
	b.seed(t, false, nil)
	var filled bool
	b.auth.touch = func(ctx context.Context, owner, id string, at time.Time) error {
		filled = !do(t, b.probe.Client, "GET", contextKey(b.hash)).Nil
		return b.touch(ctx, owner, id, at)
	}
	if _, refusal := b.authenticate(t.Context()); refusal != nil {
		t.Fatal(refusal)
	}
	if !filled {
		t.Fatal("stamped before filling the cache")
	}
	snap, err := b.store.Raw.Doc("dev_api_keys/key-1").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if stamp := timestamp(snap.Data()["last_used_at"]); stamp == nil || !b.now.Equal(*stamp) {
		t.Fatalf("last_used_at = %v", snap.Data()["last_used_at"])
	}
	for _, field := range []string{"id", "app_id", "scopes"} {
		if _, ok := snap.Data()[field]; ok {
			t.Fatalf("stamp wrote %s", field)
		}
	}
}

// D3. With the revocation marker unreadable, Python reloads the lookup once without the
// positive cache and the Firestore record decides (dev_api_key.py:221-336). Go never answers
// 503 for it. cost is GETs, fills, queries and stamps.
func TestUnreadableMarkerLetsFirestoreDecide(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name string
		// at fails the nth marker read of a cold lookup; 0 fails every Redis command.
		at   int32
		cost [4]int32
	}{
		{name: "redis refusing connections", at: 0, cost: [4]int32{4, 0, 1, 1}},
		{name: "at entry", at: 1, cost: [4]int32{4, 0, 1, 1}},
		{name: "in the cache read", at: 2, cost: [4]int32{4, 0, 1, 1}},
		{name: "after the Firestore read", at: 3, cost: [4]int32{7, 0, 2, 1}},
		{name: "after the stamp", at: 4, cost: [4]int32{8, 1, 2, 2}},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			b.seed(t, true, []any{"goals:read"})
			b.probe.fault = func(args []string) bool {
				return c.at == 0 || args[0] == "GET" && strings.HasPrefix(args[1], "api_key:revoked:") && b.probe.markers.Load() == c.at
			}
			principal, refusal := b.authenticate(t.Context())
			expectScopes(t, principal.Scopes, []string{"goals:read"}, refusal)
			b.expectCost(t, c.cost[0], c.cost[1], c.cost[2], c.cost[3])
		})
	}
	t.Run("unknown key with redis refusing connections", func(t *testing.T) {
		t.Parallel()
		b := openAuth(t)
		b.probe.fault = func([]string) bool { return true }
		if _, refusal := b.authenticate(t.Context()); refusal == nil || refusal.Status != 401 {
			t.Fatalf("want 401, got %v", refusal)
		}
	})
}

// D5. Python leaves a payload that is not a JSON object in place and disables the positive
// cache for that request: no hit, no fill (api_key_cache.py:93-115). A JSON object that fails
// validation is a miss and is refilled.
func TestCachePayloadThatIsNotAnObjectIsLeftInPlace(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		payload string
		refill  bool
	}{
		{payload: "not json"}, {payload: "[1, 2]"}, {payload: "null"}, {payload: `"text"`}, {payload: "42"},
		{payload: "{}", refill: true}, {payload: `{"user_id": "uid-test-owner"}`, refill: true},
	} {
		t.Run(c.payload, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			b.seed(t, true, []any{"goals:read"})
			do(t, b.probe.Client, "SET", contextKey(b.hash), c.payload)
			principal, refusal := b.authenticate(t.Context())
			expectScopes(t, principal.Scopes, []string{"goals:read"}, refusal)
			stored := do(t, b.probe.Client, "GET", contextKey(b.hash)).Str
			if c.refill {
				b.expectCost(t, 5, 1, 1, 1)
				if stored == c.payload {
					t.Fatal("an invalid object was not refilled")
				}
				return
			}
			b.expectCost(t, 5, 0, 1, 1)
			if stored != c.payload {
				t.Fatalf("malformed entry replaced with %q", stored)
			}
		})
	}
}

// pythonEntry is the positive entry as redis_db.cache_dev_api_key writes it: json.dumps
// with its default separators.
const pythonEntry = `{"user_id": "uid-test-owner", "scopes": ["goals:read"], "key_id": "key-1", "app_id": "developer_api", "auth_context_version": 1}`

// revokeAsPython is delete_dev_key's Redis order: the permanent marker, then the DEL of the
// positive entry (dev_api_key.py:167-189, redis_db.py:952-956).
func (b *authBench) revokeAsPython(t *testing.T) {
	do(t, b.probe.Client, "SET", markerKey(b.hash), "1")
	do(t, b.probe.Client, "DEL", contextKey(b.hash))
}

// A key revoked through Python's path is refused by Go at each checkpoint the design names:
// before the positive entry is used, after the Firestore read, in the atomic fill and before
// admission (plus after a hit). Python's own entry format is read first, so the shared cache
// is exercised as both arms write it.
func TestPythonRevocationIsRefusedAtEveryCheckpoint(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name string
		arm  func(b *authBench, t *testing.T)
	}{
		{"marker set with the entry still present", func(b *authBench, t *testing.T) {
			do(t, b.probe.Client, "SET", markerKey(b.hash), "1")
		}},
		{"after the cache hit", func(b *authBench, t *testing.T) {
			b.probe.before = func(_ context.Context, command string) {
				if command == "GET" && b.probe.gets.Load() == 4 {
					b.revokeAsPython(t)
				}
			}
		}},
		{"after the Firestore read", func(b *authBench, t *testing.T) {
			do(t, b.probe.Client, "DEL", contextKey(b.hash))
			scan := b.auth.scan
			b.auth.scan = func(ctx context.Context, digest string) ([]docstore.ScanRow, error) {
				rows, err := scan(ctx, digest)
				b.revokeAsPython(t)
				return rows, err
			}
		}},
		{"in the atomic fill", func(b *authBench, t *testing.T) {
			do(t, b.probe.Client, "DEL", contextKey(b.hash))
			b.probe.before = func(_ context.Context, command string) {
				if command == "EVAL" {
					b.revokeAsPython(t)
				}
			}
		}},
		{"before admission", func(b *authBench, t *testing.T) {
			do(t, b.probe.Client, "DEL", contextKey(b.hash))
			b.auth.touch = func(ctx context.Context, owner, id string, at time.Time) error {
				b.revokeAsPython(t)
				return b.touch(ctx, owner, id, at)
			}
		}},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			b := openAuth(t)
			b.seed(t, true, []any{"goals:read"})
			do(t, b.probe.Client, "SET", contextKey(b.hash), pythonEntry)
			c.arm(b, t)
			if _, refusal := b.authenticate(t.Context()); refusal == nil || refusal.Status != 401 {
				t.Fatalf("revoked key: want 401, got %v", refusal)
			}
			if c.name == "marker set with the entry still present" && (b.queries.Load() != 0 || b.probe.fills.Load() != 0) {
				t.Fatalf("a marked key reached Firestore or the fill: queries %d fills %d", b.queries.Load(), b.probe.fills.Load())
			}
			if c.name != "marker set with the entry still present" && !do(t, b.probe.Client, "GET", contextKey(b.hash)).Nil {
				t.Fatal("a positive entry survived the revocation")
			}
			// Every later request is refused before the entry or Firestore is read.
			queries := b.queries.Load()
			if _, refusal := b.authenticate(t.Context()); refusal == nil || refusal.Status != 401 || b.queries.Load() != queries {
				t.Fatalf("later request: %v, queries %d -> %d", refusal, queries, b.queries.Load())
			}
		})
	}
	t.Run("python entry is a hit", func(t *testing.T) {
		t.Parallel()
		b := openAuth(t)
		do(t, b.probe.Client, "SET", contextKey(b.hash), pythonEntry)
		principal, refusal := b.authenticate(t.Context())
		expectScopes(t, principal.Scopes, []string{"goals:read"}, refusal)
		if principal.Tenant != "uid-test-owner" || principal.RateKey != "dev:uid-test-owner:developer_api:key-1" {
			t.Fatalf("principal %+v", principal)
		}
		b.expectCost(t, 4, 0, 0, 0)
	})
}
