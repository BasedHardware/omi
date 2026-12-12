package gatewaypolicy

import (
	"math"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

func nextProvider(w world, route rules.Route, class rules.FailureClass) []bool {
	lane := w.lane(route.LaneID)
	var allowed []bool
	for _, ref := range route.Refs() {
		allowed = append(allowed, rules.CanTryNextProvider(w.config.PT, lane, route, ref, class))
	}
	return allowed
}

func TestFallbackVectors(t *testing.T) {
	runVectors(t, "fallback", 1200, func(w world, in fields) fields {
		route := w.routes[in.str("route")]
		class := failureClass(t, in.str("failure_class"))
		return fields{
			"lkg_eligible":  rules.LKGEligible(w.lane(route.LaneID), route, class),
			"next_provider": nextProvider(w, route, class),
			"retryable":     rules.Retryable(class),
		}
	})
}

func TestLKGVectors(t *testing.T) {
	runVectors(t, "lkg", 1200, func(w world, in fields) fields {
		resolved := w.resolved(in.str("active"), in.str("last_known_good"))
		route, _ := rules.SelectLKG(resolved, failureClass(t, in.str("failure_class")))
		return fields{"route": route.ID}
	})
}

func TestResolveChatVectors(t *testing.T) {
	runVectors(t, "resolve_chat", 1100, func(w world, in fields) fields {
		switches := rules.DefaultSwitches()
		switches.DreamOnDemand = in.flag("dream_on_demand_enabled")
		resolved, rejection := rules.ResolveChat(w.config, switches, in.obj("body"))
		if rejection != nil {
			return rejected(rejection)
		}
		return fields{
			"lane":                 resolved.Lane.ID,
			"active":               resolved.Active.ID,
			"last_known_good":      resolved.LastKnownGood.ID,
			"active_dream_mode":    string(resolved.Active.DreamMode),
			"active_reserved_only": resolved.Active.ReservedCapacityOnly,
			"model":                resolved.Request.Model,
			"message_count":        len(resolved.Request.Messages),
			"has_response_format":  resolved.Request.ResponseFormat != nil,
			"forwarded_keys":       sortedKeys(resolved.Request.Forwarded),
		}
	})
}

func resolveOther(w world, in fields) (rules.ResolvedSingle, *rules.Rejection) {
	body := in.obj("body")
	if in.str("surface") == "embeddings" {
		resolved, _, rejection := rules.ResolveEmbedding(w.config, body)
		return resolved, rejection
	}
	resolved, _, rejection := rules.ResolveSystemOne(w.config, body, sortedKeys(fields(body).obj("questions")))
	return resolved, rejection
}

func TestResolveOtherVectors(t *testing.T) {
	runVectors(t, "resolve_other", 140, func(w world, in fields) fields {
		resolved, rejection := resolveOther(w, in)
		if rejection != nil {
			return rejected(rejection)
		}
		return fields{"lane": resolved.Lane.ID, "route": resolved.Route.ID}
	})
}

func TestCanaryBucketVectors(t *testing.T) {
	runVectors(t, "canary_bucket", 20, func(_ world, in fields) fields {
		bucket := rules.CanaryBucket(in.str("route_artifact_id"), in.list("messages"), SHA256Hex)
		return fields{"bucket_hundredths": int64(math.Round(bucket * 100))}
	})
}

func serve(w world, in fields) fields {
	resolved := w.resolved(in.str("active"), in.str("last_known_good"))
	resolved.Request.Messages = in.list("messages")
	var bucket float64
	if rules.NeedsCanaryBucket(resolved) {
		bucket = rules.CanaryBucket(resolved.Active.ID, resolved.Request.Messages, SHA256Hex)
	}
	serving, rejection := rules.SelectServing(resolved, bucket)
	if rejection != nil {
		return rejected(rejection)
	}
	return fields{"route": serving.Route.ID, "serving_class": string(serving.Class), "is_lkg": serving.IsLKG}
}

func TestServingVectors(t *testing.T) {
	runVectors(t, "serving", 100, serve)
}

// The Dream gate vectors run Python's whole pre-dispatch path, so they are compared with
// Serve: the serving selection followed by the capacity gate.
func TestDreamGateVectors(t *testing.T) {
	runVectors(t, "dream_gate", 7, func(w world, in fields) fields {
		_, rejection := w.snapshot.Serve(w.resolved(in.str("route"), in.str("route")))
		if rejection != nil {
			out := rejected(rejection)
			out["passes"] = false
			return out
		}
		return fields{"passes": true}
	})
}

func credentialRejection(t *testing.T, w world, in fields) *rules.Rejection {
	t.Helper()
	mode, known := rules.ParseCredentialMode(in.str("mode"))
	if !known {
		t.Fatalf("unknown credential mode %q", in.str("mode"))
	}
	switch in.str("kind") {
	case "admit":
		source, sourceKnown := rules.ParseCredentialSource(in.str("source"))
		if !sourceKnown {
			t.Fatalf("unknown credential source %q", in.str("source"))
		}
		return rules.CheckCredentials(w.routes[in.str("route")], mode, source)
	case "map":
		return rules.MapProviderFailure(failureClass(t, in.str("failure_class")), mode)
	case "unsupported":
		return rules.UnsupportedProvider(in.str("provider"), mode)
	}
	t.Fatalf("unknown credentials vector kind %q", in.str("kind"))
	return nil
}

func TestCredentialVectors(t *testing.T) {
	runVectors(t, "credentials", 50, func(w world, in fields) fields {
		if rejection := credentialRejection(t, w, in); rejection != nil {
			return rejected(rejection)
		}
		return fields{}
	})
}
