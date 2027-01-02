package apidreplay

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/accountreadsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/insightstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/transcribehttp"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestWave11C(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"account", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			s := accountreadsstore.New(e.Docs)
			u, err := userstail.AccountReadsUnit(userstail.AccountReadsPorts{Control: s, Deletion: s, GraceDays: 14})
			if err != nil {
				t.Fatal(err)
			}
			return u
		}},
		{"advice", func(_ *testing.T, e env) apix.Unit {
			s := insightstore.New(e.Docs, e.Clock, func() string { return mutationID(e) }, e.Variables["MEMORY_V3_CURSOR_SECRET"], 10*time.Minute)
			return insights.Unit(s)
		}},
		{"entitlements", func(_ *testing.T, e env) apix.Unit {
			return entitlements.Unit(entitlements.Ports{Store: entitlementstore.NewUsage(e.Docs), Clock: e.Clock})
		}},
		{"folder", folderUnit},
		{"folders", folderUnit},
		{"goals", goalReadsUnit},
		{"preferences", usersReplayUnit},
		{"speech", func(t *testing.T, _ env) apix.Unit {
			t.Helper()
			u, err := transcribehttp.AvailabilityUnit()
			if err != nil {
				t.Fatal(err)
			}
			return u
		}},
		{"tasks", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			u, err := taskintegrations.ReadsUnit(taskintegrationsstore.New(e.Docs, nil, nil, nil))
			if err != nil {
				t.Fatal(err)
			}
			return u
		}},
		{"users", func(t *testing.T, e env) apix.Unit {
			t.Helper()
			u, err := userstail.UsageQuotaUnit(usagequotastore.New(e.Docs, e.Clock), func() {})
			if err != nil {
				t.Fatal(err)
			}
			return u
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/wave11c-"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}
