package updatesstore

import (
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// A second rollback can reach its precommit fence after another writer published.
func TestOverlappingRollback(t *testing.T) {
	db := redistest.Open(t, os.Getenv)
	src, err := os.ReadFile("../../../../backend/database/redis_db.py")
	if err != nil {
		t.Fatal(err)
	}
	_, script, found := strings.Cut(string(src), `_PUBLISH_BETA_POINTER_CACHE = r.register_script("""`)
	script, _, ended := strings.Cut(script, `"""`)
	if !found || !ended {
		t.Fatal("missing Python publisher")
	}
	ctx := t.Context()
	p, err := NewPointerCache(db, clock.System{}, redistest.Unique(t, "rollback"), nil)
	if err != nil {
		t.Fatal(err)
	}
	key := pointerPath(rules.MacOS, rules.Beta)
	live, lkg := p.cache.key(key), p.cache.key(key+":lkg")
	published := `{"pointer":{"generation":5},"manifest":{"version":"test"}}`
	pending := `{"pointer":{"generation":5},"pending":true}`
	for _, k := range []string{live, lkg} {
		if _, err = db.Do(ctx, "SET", k, published, "EX", "2592000"); err != nil {
			t.Fatal(err)
		}
	}
	want, err := db.Do(ctx, "EVAL", script, "2", live, lkg, "5", pending, "300", "300")
	if err != nil || want.Str != published {
		t.Fatalf("Python fence: %v %v", want, err)
	}
	if !p.rollback(ctx, map[string]any{"generation": int64(5)}, nil) {
		t.Fatal("pending write failed")
	}
	for _, k := range []string{live, lkg} {
		if got, ok, getErr := db.Get(ctx, k); getErr != nil || !ok || got != want.Str {
			t.Errorf("overlapping rollback: %s, Python %s, err %v", got, want.Str, getErr)
		}
	}
}
