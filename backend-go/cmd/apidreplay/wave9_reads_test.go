package apidreplay

import (
	"context"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestWave9PureReads(t *testing.T) {
	records := pythonRecords(t)
	activity := func(d *apitest.Deps) { d.RecordsActivity = records }
	t.Run("wave9-appscatalog", func(t *testing.T) {
		// The catalog keys are global. Reserve them before replay seeds Redis,
		// then check each warm-cache read and remove its seed between cases.
		keys := reserveCatalogKeys(t, redistest.Open(t, os.Getenv))
		replay(t, "testdata/wave9-appscatalog", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			for _, key := range keys {
				before, seeded, err := e.Redis.Get(t.Context(), key)
				if err != nil {
					t.Fatal(err)
				}
				t.Cleanup(func() {
					ctx := context.WithoutCancel(t.Context())
					if after, exists, err := e.Redis.Get(ctx, key); err != nil || exists != seeded || after != before {
						t.Errorf("catalog cache %q changed during read: %v", key, err)
					}
					if _, err := e.Redis.Del(ctx, key); err != nil {
						t.Error(err)
					}
				})
			}
			store := appsstore.New(e.Docs, e.Redis, e.Clock)
			return appscatalog.Unit(appscatalog.Ports{Catalog: store, Viewer: store, Signals: store, Creators: store})
		}, activity)
	})
	t.Run("wave9-integrations", func(t *testing.T) {
		replay(t, "testdata/wave9-integrations", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			store, err := integrationsstore.New(e.Docs, e.Redis)
			if err != nil {
				t.Fatal(err)
			}
			return integrations.UserUnit(integrationsstore.Bind(store, nil, integrationsstore.ChannelConfig{}, integrationsstore.Views{}))
		}, activity)
	})
	t.Run("wave9-mcp-metadata", func(t *testing.T) {
		replay(t, "testdata/wave9-mcp-metadata", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			unit, err := mcpoauth.MetadataUnit(mcpoauth.MetadataConfig{
				Issuer:   e.Variables["MCP_AUTHORIZATION_SERVER_URL"],
				Resource: e.Variables["MCP_RESOURCE_URL"],
			})
			if err != nil {
				t.Fatal(err)
			}
			return unit
		})
	})
}
