package devapistore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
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
	gets, fills atomic.Int32
	before      func(context.Context, string)
}

func (p *commandProbe) Do(ctx context.Context, args ...string) (redisx.Value, error) {
	switch args[0] {
	case "GET":
		p.gets.Add(1)
	case "EVAL":
		p.fills.Add(1)
	}
	if p.before != nil {
		p.before(ctx, args[0])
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
	project     string
}

func openAuth(t *testing.T) *authBench {
	t.Helper()
	fs := docstoretest.Open(t)
	redis := &commandProbe{Client: redistest.Open(t, os.Getenv)}
	raw := redistest.Unique(t, "") + redistest.Unique(t, "")
	sum := sha256.Sum256([]byte(raw))
	projectPath, _ := strings.CutPrefix(fs.Raw.Doc(devCollection+"/key-1").Path, "projects/")
	project, _, ok := strings.Cut(projectPath, "/databases/")
	if !ok {
		t.Fatal("emulator document path does not name a project")
	}
	b := &authBench{
		store: fs, probe: redis, token: prefix + raw, hash: hex.EncodeToString(sum[:]), project: project,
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
	b.auth.scan = func(ctx context.Context, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
		b.queries.Add(1)
		return fs.Store.ScanGlobal(ctx, scan)
	}
	return b
}

func (b *authBench) touch(ctx context.Context, id string, at time.Time, scopes []string) error {
	b.touches.Add(1)
	scopeField := map[string]any{"nullValue": nil}
	if scopes != nil {
		values := make([]map[string]string, 0, len(scopes))
		for _, scope := range scopes {
			values = append(values, map[string]string{"stringValue": scope})
		}
		scopeField = map[string]any{"arrayValue": map[string]any{"values": values}}
	}
	payload, err := json.Marshal(map[string]any{"fields": map[string]any{
		"id": map[string]string{"stringValue": id}, "app_id": map[string]string{"stringValue": appID},
		"scopes": scopeField, "last_used_at": map[string]string{"timestampValue": at.Format(time.RFC3339Nano)},
	}})
	if err != nil {
		return err
	}
	query := url.Values{"currentDocument.exists": {"true"}, "updateMask.fieldPaths": {"id", "app_id", "scopes", "last_used_at"}}
	endpoint := fmt.Sprintf("http://%s/v1/projects/%s/databases/(default)/documents/dev_api_keys/%s?%s",
		os.Getenv(docstoretest.HostEnv), b.project, url.PathEscape(id), query.Encode())
	req, err := http.NewRequestWithContext(ctx, http.MethodPatch, endpoint, bytes.NewReader(payload))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := (&http.Client{Timeout: 5 * time.Second}).Do(req)
	if err != nil {
		return err
	}
	if err := resp.Body.Close(); err != nil {
		return err
	}
	switch resp.StatusCode {
	case http.StatusOK:
		return nil
	case http.StatusNotFound:
		return docstore.ErrMissing
	default:
		return fmt.Errorf("emulator update: status %d", resp.StatusCode)
	}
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
			decoded, valid := decodeCache(string(payload))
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
		{name: "unreadable final marker", marker: "", expectStatus: 503},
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
				b.auth.touch = func(ctx context.Context, id string, at time.Time, scopes []string) error {
					do(t, b.probe.Client, "SET", markerKey(b.hash), c.marker)
					return b.touch(ctx, id, at, scopes)
				}
			}
			_, refusal := b.authenticate(t.Context())
			if refusal == nil || refusal.Status != c.expectStatus {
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
	}{
		{"revoked", "1", 401},
		{"unknown", "", 503},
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
			if _, refusal := b.authenticate(t.Context()); refusal == nil || refusal.Status != tc.status {
				t.Fatalf("want %d from the cache-hit checkpoint, got %v", tc.status, refusal)
			}
			b.expectCost(t, 9, 1, 1, 1)
		})
	}
}

func TestDisappearingCredentialCannotCompleteLookup(t *testing.T) {
	t.Parallel()
	b := openAuth(t)
	b.seed(t, false, nil)
	b.auth.touch = func(ctx context.Context, id string, at time.Time, scopes []string) error {
		if _, err := b.store.Raw.Doc(devCollection + "/" + id).Delete(ctx); err != nil {
			return err
		}
		return b.touch(ctx, id, at, scopes)
	}
	if _, refusal := b.authenticate(t.Context()); refusal == nil || refusal.Status != 401 {
		t.Fatalf("a disappearing credential completed admission: %v", refusal)
	}
	if b.store.Exists(t, "dev_api_keys/key-1") {
		t.Fatal("update recreated the credential")
	}
}
