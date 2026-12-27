package apidreplay

import (
	"context"
	"encoding/json"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestFairUsePython(t *testing.T) {
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	replay(t, unpackCases(t, "fair-use"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		seedSpeech(t, e)
		cfg := supportadmin.FairUseConfig()
		cfg.FairUseEnabled = e.Variables["FAIR_USE_ENABLED"] == "true"
		cfg.DecayEnabled = e.Variables["FAIR_USE_THROTTLE_DECAY_ENABLED"] != "false"
		meter, err := supportadminstore.NewMeter(e.Redis, e.Clock, cfg.FairUseEnabled, 60)
		if err != nil {
			t.Fatal(err)
		}
		store, err := supportadminstore.New(e.Docs, nil)
		if err != nil {
			t.Fatal(err)
		}
		return supportadmin.FairUseUnit(cfg, supportadmin.Ports{Clock: e.Clock, Meter: meter}, store)
	}, func(d *apitest.Deps) {
		d.Auth = make(apix.Authenticators)
		d.Auth[apix.AuthFirebaseUser] = cohortIdentity{}
		d.Auth[apix.AuthAdminKeyUID] = admin
		d.Auth[apix.AuthAdminKey] = supportadmin.FairUseAdmin{Authenticator: admin}
	})
}

// The common replay tracks key existence and TTL. Check the contents of
// the speech meter's sorted sets and hashes as well.
func seedSpeech(t *testing.T, e env) {
	t.Helper()
	var c struct {
		Given struct {
			ZSets  map[string]map[string]string `json:"redis_zsets"`
			Hashes map[string]map[string]string `json:"redis_hashes"`
		} `json:"given"`
	}
	if err := json.Unmarshal(e.Raw, &c); err != nil {
		t.Fatal(err)
	}
	for op, keys := range map[string]map[string]map[string]string{"ZADD": c.Given.ZSets, "HSET": c.Given.Hashes} {
		for key, fields := range keys {
			for k, v := range fields {
				if op == "ZADD" {
					k, v = v, k
				}
				if _, err := e.Redis.Do(t.Context(), op, key, k, v); err != nil {
					t.Fatal(err)
				}
			}
			before, err := e.Redis.Do(t.Context(), "DUMP", key)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() {
				after, err := e.Redis.Do(context.WithoutCancel(t.Context()), "DUMP", key)
				if err != nil || after.Str != before.Str {
					t.Errorf("speech counters changed: %v", err)
				}
			})
		}
	}
}

func supportCase(id string) bool {
	return strings.HasPrefix(id, "fair-use-") || strings.HasPrefix(id, "device-diagnostics-")
}
