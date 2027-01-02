package apidreplay

import (
	"context"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskspacestailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskspacestail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestWave9SpacesMessaging(t *testing.T) {
	t.Parallel()
	t.Run("spaces", func(t *testing.T) {
		t.Parallel()
		replay(t, "testdata/spaces", func(_ *testing.T, e env) apix.Unit {
			spaces := taskspacestail.Spaces{
				Enabled: strings.EqualFold(e.Variables["SPACES_SYNC_API_ENABLED"], "true"),
				Secret:  []byte(e.Variables["ENCRYPTION_SECRET"]),
				Limits:  taskspacestailstore.Store{Redis: e.Redis},
			}
			if e.Variables["DIRECTORY_ROUTING_MODE"] == "new_owners" {
				spaces.Cell = emptyPersonalCell{}
			}
			return taskspacestail.SpacesUnit(spaces)
		})
	})
	t.Run("messaging-links", func(t *testing.T) {
		t.Parallel()
		replay(t, "testdata/messaging-links", func(_ *testing.T, e env) apix.Unit {
			lookup := func(k string) (string, bool) { v, ok := e.Variables[k]; return v, ok }
			return integrationstail.LinksUnit(integrationstailstore.Store{Docs: e.Docs}, integrationsstore.Unlinker(e.Docs, e.Clock, lookup))
		})
	})
}

// emptyPersonalCell mirrors the fresh enrollment in scripts/parity/record-spaces.sh.
// The snapshot fixture exercises the HTTP transport, not a serving Postgres adapter.
type emptyPersonalCell struct{ taskspacestail.Cell }

func (emptyPersonalCell) Directory(_ context.Context, c apix.Call, sid string) (string, bool, error) {
	return "cell1", sid == c.Tenant(), nil
}

func (emptyPersonalCell) Snapshot(context.Context, apix.Call, taskspacestail.SnapshotQuery) (taskspacestail.SnapshotPage, error) {
	return taskspacestail.SnapshotPage{Epoch: 1}, nil
}
