package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestFairUse(t *testing.T) {
	key, err := apix.NewAdminKey(apitest.TestAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	replay(t, "testdata/fair-use", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		cfg := supportadmin.FairUseConfig()
		cfg.FairUseEnabled = e.Variables["FAIR_USE_ENABLED"] == "true"
		ports, err := supportadminstore.FairUsePorts(e.Docs, e.Redis, e.Clock, cfg.FairUseEnabled, 60)
		if err != nil {
			t.Fatal(err)
		}
		unit := supportadmin.FairUseUnit(cfg, ports)
		return unit
	}, func(d *apitest.Deps) {
		d.Fences = append(d.Fences, supportadminstore.CaseLimit{Clock: d.Clock})
		d.Auth = make(apix.Authenticators)
		d.Auth[apix.AuthAdminKey] = supportadminstore.FairUseAdmin{Authenticator: key}
	})
}
