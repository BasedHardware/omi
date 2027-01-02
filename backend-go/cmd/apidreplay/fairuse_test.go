package apidreplay

import (
	"context"
	"encoding/json"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestFairUsePython(t *testing.T) {
	t.Parallel()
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
		reg := prometheus.NewRegistry()
		observe, err := supportadminstore.NewFairMetrics(reg)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { checkFairMetrics(t, e.Raw, reg) })
		return supportadmin.FairUseUnit(cfg, supportadmin.Ports{Clock: e.Clock, Meter: meter, ObserveFair: observe}, store)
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

func checkFairMetrics(t *testing.T, raw []byte, registry *prometheus.Registry) {
	t.Helper()
	type sample struct {
		Name   string            `json:"name"`
		Labels map[string]string `json:"labels"`
		Value  float64           `json:"value"`
	}
	var record struct {
		Then struct {
			Metrics []sample `json:"fair_use_metrics"`
		} `json:"then"`
	}
	if err := json.Unmarshal(raw, &record); err != nil {
		t.Fatal(err)
	}
	if record.Then.Metrics == nil {
		return
	}
	families, err := registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	got := map[string]sample{}
	for _, family := range families {
		if !strings.HasPrefix(family.GetName(), "omi_fair_use_") && family.GetName() != "omi_fallback_total" {
			continue
		}
		for _, metric := range family.Metric {
			value := metric.GetGauge().GetValue() + metric.GetCounter().GetValue()
			if value == 0 {
				continue
			}
			labels := map[string]string{}
			for _, pair := range metric.Label {
				labels[pair.GetName()] = pair.GetValue()
			}
			s := sample{family.GetName(), labels, value}
			got[compact(t, s)] = s
		}
	}
	for _, want := range record.Then.Metrics {
		key := compact(t, want)
		if _, ok := got[key]; !ok {
			t.Errorf("missing Python metric %s", key)
		}
		delete(got, key)
	}
	if len(got) > 0 {
		t.Errorf("extra metrics %v", got)
	}
}
