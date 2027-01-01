package devapistore

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// pythonEntry is the positive entry as redis_db.cache_dev_api_key writes it: json.dumps
// with its default separators.
const pythonEntry = `{"user_id": "uid-test-owner", "scopes": ["goals:read"], "key_id": "key-1", "app_id": "developer_api", "auth_context_version": 1}`

// revokeAsPython is delete_dev_key's Redis order: the permanent marker, then the DEL of the
// positive entry (dev_api_key.py:167-189, redis_db.py:952-956).
func (b *authBench) revokeAsPython(t *testing.T) {
	t.Helper()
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
		arm  func(t *testing.T, b *authBench)
	}{
		{"marker set with the entry still present", func(t *testing.T, b *authBench) {
			t.Helper()
			do(t, b.probe.Client, "SET", markerKey(b.hash), "1")
		}},
		{"after the cache hit", func(t *testing.T, b *authBench) {
			t.Helper()
			b.probe.before = func(_ context.Context, command string) {
				if command == "GET" && b.probe.gets.Load() == 4 {
					b.revokeAsPython(t)
				}
			}
		}},
		{"after the Firestore read", func(t *testing.T, b *authBench) {
			t.Helper()
			do(t, b.probe.Client, "DEL", contextKey(b.hash))
			scan := b.auth.scan
			b.auth.scan = func(ctx context.Context, digest string) ([]docstore.ScanRow, error) {
				rows, err := scan(ctx, digest)
				b.revokeAsPython(t)
				return rows, err
			}
		}},
		{"in the atomic fill", func(t *testing.T, b *authBench) {
			t.Helper()
			do(t, b.probe.Client, "DEL", contextKey(b.hash))
			b.probe.before = func(_ context.Context, command string) {
				if command == "EVAL" {
					b.revokeAsPython(t)
				}
			}
		}},
		{"before admission", func(t *testing.T, b *authBench) {
			t.Helper()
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
			c.arm(t, b)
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
