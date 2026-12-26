package apidreplay

import (
	"context"
	"crypto/sha256"
	"errors"
	"strings"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devtailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/mcpkeys"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDeveloperKeys(t *testing.T) {
	allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
	replay(t, "testdata/developer-keys", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return developer.Inventory(devapistore.New(e.Docs, e.Clock, 0), developer.Fences{Cutover: allow, Directory: allow})
	}, fixtureFirebase)
}

func TestDeveloperKeyChanges(t *testing.T) {
	replay(t, "testdata/developer-write", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store := &devtailstore.Store{Docs: e.Docs, Redis: e.Redis, Clock: e.Clock, MCPApp: mcpkeys.GrantApp, Generate: func() (string, string) {
			// The hermetic app consumes the first three UUIDs from seed 7.
			sum := sha256.Sum256([]byte("parity-id:7:4"))
			id := uuid.UUID(sum[:16])
			id[6] = id[6]&15 | 64
			id[8] = id[8]&63 | 128
			return id.String(), strings.Repeat("ab", 16)
		}}
		return devtail.Unit(store, func(context.Context, apix.Call, apix.Input) *apix.Error { return nil })
	}, fixtureFirebase)
}

func fixtureFirebase(d *apitest.Deps) {
	d.Auth = make(apix.Authenticators)
	d.Auth[apix.AuthFirebaseUser] = devapistore.FirebaseBearer(func(_ context.Context, token string) (string, error) {
		if uid, ok := strings.CutPrefix(token, "fixture-"); ok {
			return uid, nil
		}
		return "", errors.New("invalid test token")
	})
}
