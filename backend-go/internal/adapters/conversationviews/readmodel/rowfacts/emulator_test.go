package rowfacts

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type live struct{}

func (live) Err() error     { return nil }
func (live) Tenant() string { return owner }

// New over a real tenant read: the owner document and users/{uid}/transcript_corrections/{id}.
func TestNewReadsTenantPathsOnEmulator(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	ctx := t.Context()
	for path, fields := range map[string]map[string]any{
		"users/" + owner: {"time_zone": "America/Chicago"},
		"users/" + owner + "/transcript_corrections/c1": {"source": seal(t, rowsJSON)},
	} {
		if _, err := bench.Raw.Doc(path).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	b := budget(start())
	err := bench.Store.ReadTenant(ctx, live{}, func(tx docstore.TenantReadTx) error {
		facts := New(tx, owner, codec(), clock.Fixed{T: start()}, NewZoneCache(4), b)
		if got := zoneOf(t, facts); got != "America/Chicago" {
			t.Errorf("zone %v", got)
		}
		rows, err := facts.Overlay("c1", nil)
		if err != nil || !same(rows, wantRows()) {
			t.Errorf("rows %#v err %v", rows, err)
		}
		if _, err := facts.Overlay("absent", nil); err == nil {
			t.Error("absent overlay read as present")
		}
		return nil
	})
	if err != nil || b.Charged != 2 {
		t.Fatalf("read %v charged %d", err, b.Charged)
	}
}
