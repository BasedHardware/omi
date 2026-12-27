package apidreplay

import (
	"bytes"
	"context"
	"encoding/base64"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestAppPersonasPython(t *testing.T) {
	replay(t, unpackCases(t, "app-personas"), func(_ *testing.T, e env) apix.Unit {
		return appscatalog.PersonaUnit(appsstore.New(e.Docs, e.Redis, e.Clock))
	})
}

func TestAppKeysPython(t *testing.T) {
	replay(t, unpackCases(t, "app-keys"), func(_ *testing.T, e env) apix.Unit {
		var entropy [26]byte
		for i := range entropy {
			entropy[i] = byte(i)
		}
		return appscatalog.KeyUnit(appsstore.New(e.Docs, e.Redis, e.Clock), e.Clock, bytes.NewReader(entropy[:]).Read)
	})
}
func TestAppRemovalPython(t *testing.T) {
	replay(t, unpackCases(t, "app-removal"), func(_ *testing.T, e env) apix.Unit {
		return appscatalog.RemovalUnit(appsstore.New(e.Docs, e.Redis, e.Clock))
	})
}

func reserveCatalogKeys(t *testing.T, db *redisx.Client) []string {
	t.Helper()
	keys := []string{"cache:public_approved_apps:v3:zlib"}
	for _, name := range []string{"get_public_approved_apps_data:v2", "get_popular_apps_data:v2"} {
		keys = append(keys, "cache:"+base64.StdEncoding.EncodeToString([]byte(name)))
	}
	return reserveAppKeys(t, db, keys)
}
func reserveAppKeys(t *testing.T, db *redisx.Client, keys []string) []string {
	t.Helper()
	exists, err := db.Do(t.Context(), append([]string{"EXISTS"}, keys...)...)
	if err != nil || exists.Int != 0 {
		t.Fatalf("need unused test catalog keys: %v", err)
	}
	t.Cleanup(func() {
		if _, err := db.Do(context.WithoutCancel(t.Context()), append([]string{"DEL"}, keys...)...); err != nil {
			t.Error(err)
		}
	})
	return keys
}
