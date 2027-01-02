package apidreplay

import (
	"context"
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devapistore"
	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	mcpscopes "github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestDeveloperKeys(t *testing.T) {
	t.Parallel()
	allow := func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error) { return nil, nil }
	replay(t, unpackCases(t, "developer-keys"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return developer.Inventory(devapistore.New(e.Docs, e.Clock, 0).ListAdmittedKeys, mcpscopes.ReadOnlyScopes(), developer.Fences{Cutover: allow, Directory: allow})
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
