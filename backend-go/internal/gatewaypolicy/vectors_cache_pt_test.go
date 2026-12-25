package gatewaypolicy

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

func TestCachePolicyVectors(t *testing.T) {
	runVectors(t, "cache_policy", 360, func(w world, in fields) fields {
		return fields{"mode": string(rules.LaneCachePolicy(w.config.Cache, in.str("lane"), in.str("provider")))}
	})
}

func TestCachePlanVectors(t *testing.T) {
	runVectors(t, "cache_plan", 100, func(w world, in fields) fields {
		lane, known := w.config.Lanes[in.str("lane")]
		if !known {
			t.Fatalf("cache_plan vector names an unknown lane %q", in.str("lane"))
		}
		switches := rules.DefaultSwitches()
		switches.OutlineExplicitCache = in.flag("outline_explicit_cache")
		ref := rules.ProviderRef{Provider: in.str("provider"), Model: in.str("model")}
		plan := rules.PlanCache(w.config, switches, lane, ref, in.obj("request"), SHA256Hex)
		return fields{
			"decision": fields{
				"lane": plan.Decision.Lane, "mode": string(plan.Decision.Mode),
				"prefix_tokens": plan.Decision.PrefixTokens, "seed": plan.Decision.Seed,
			},
			"request": plan.Request,
		}
	})
}

func cacheRequest(t *testing.T, in fields) fields {
	t.Helper()
	switch in.str("kind") {
	case "provider_request":
		request := in.obj("request")
		return fields{
			"request":         rules.ScopeCacheKey(request, in.str("owner"), SHA256Hex),
			"cache_requested": rules.CacheRequestedForOpenAI(request),
		}
	case "owner_scope":
		tenant, hasTenant := in["tenant_id"].(string)
		return fields{"scope": rules.CacheOwnerScope(tenant, hasTenant, in.str("user_uid"))}
	case "anthropic":
		requested, ttl := rules.AnthropicCacheRequest(in.obj("request"))
		return fields{"cache_requested": requested, "cache_write_ttl": ttl}
	}
	t.Fatalf("unknown cache_request vector kind %q", in.str("kind"))
	return nil
}

func TestCacheRequestVectors(t *testing.T) {
	runVectors(t, "cache_request", 39, func(_ world, in fields) fields { return cacheRequest(t, in) })
}

func states(t *testing.T, raw fields) rules.States {
	t.Helper()
	out := rules.States{}
	for model := range raw {
		state, known := rules.ParseReservationState(raw.str(model))
		if !known {
			t.Fatalf("unknown reservation state %q", raw.str(model))
		}
		out[model] = state
	}
	return out
}

func stateNames(s rules.States) fields {
	out := fields{}
	for model, state := range s {
		out[model] = string(state)
	}
	return out
}

// ptSwitches builds the switches of a reserved-capacity vector directly. The pin is not
// passed through ParseSwitches because the vectors include pins that it refuses at
// start-up, and the rules must still answer for them as Python does.
func ptSwitches(t *testing.T, in fields) rules.Switches {
	t.Helper()
	switches := rules.DefaultSwitches()
	switches.PTPin = in.str("pin")
	switches.PTOverrides = map[string]rules.StateOverride{}
	for model := range in.obj("overrides") {
		override, known := rules.ParseStateOverride(in.obj("overrides").str(model))
		if !known {
			t.Fatalf("unknown state override %q", in.obj("overrides").str(model))
		}
		switches.PTOverrides[model] = override
	}
	return switches
}

func TestPTStatesVectors(t *testing.T) {
	runVectors(t, "pt_states", 81, func(w world, in fields) fields {
		switches := ptSwitches(t, in)
		observed := states(t, in.obj("observed"))
		effective := rules.EffectiveStates(w.config.PT, switches, observed)
		return fields{
			"effective": stateNames(effective),
			"cutover":   stateNames(rules.CutoverStates(w.config.PT, switches, observed, effective)),
		}
	})
}

func TestPTActionVectors(t *testing.T) {
	runVectors(t, "pt_action", 750, func(w world, in fields) fields {
		action, valid := rules.ManagedAction(
			w.config.PT, in.str("anchor"), states(t, in.obj("states")), in.str("pin"), in.str("lane"))
		if !valid {
			return fields{"invalid_pin": true}
		}
		return fields{"kind": string(action.Kind), "model": action.Model}
	})
}

func TestPTPlanVectors(t *testing.T) {
	runVectors(t, "pt_plan", 790, func(w world, in fields) fields {
		dream := rules.DreamNone
		if name := in.str("dream_mode"); name != "" {
			mode, known := rules.ParseDreamMode(name)
			if !known {
				t.Fatalf("unknown Dream mode %q", name)
			}
			dream = mode
		}
		plan, failure, ok := rules.AttemptPlan(w.config.PT, ptSwitches(t, in), rules.PlanFacts{
			Anchor: in.str("anchor"), Dream: dream, ProductLane: in.str("lane"),
			Observed: states(t, in.obj("observed")),
		})
		if !ok {
			return fields{"failure_class": string(failure)}
		}
		return fields{"plan": []any{fields{"model": plan.Model, "capacity": string(plan.Capacity)}}}
	})
}

func TestPTGuardVectors(t *testing.T) {
	runVectors(t, "pt_guard", 288, func(w world, in fields) fields {
		observed := states(t, in.obj("states"))
		return fields{
			"blocked":              rules.GuardManagedCutover(w.config.PT, in.str("model"), in.flag("dream"), observed),
			"hold_retiring_stream": rules.HoldRetiringStream(w.config.PT, in.str("model"), in.flag("dream"), observed),
		}
	})
}

func TestPTFailureVectors(t *testing.T) {
	runVectors(t, "pt_failure", 528, func(_ world, in fields) fields {
		capacity, known := rules.ParseCapacity(in.str("capacity"))
		if !known {
			t.Fatalf("unknown capacity %q", in.str("capacity"))
		}
		status, message := int(in.num("status")), in.str("message")
		class, _ := rules.ClassifyVertexRejection(status, message, capacity)
		return fields{
			"exhausted":                     rules.CapacityExhausted(status, message),
			"absent":                        rules.CapacityAbsent(status, message),
			"model_unavailable":             rules.ModelUnavailable(status, message),
			"reserved_capacity_unavailable": rules.ReservedCapacityFailed(status, message, capacity, in.flag("dream")),
			"failure_class_4xx":             string(class),
		}
	})
}
