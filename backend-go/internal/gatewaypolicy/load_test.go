package gatewaypolicy

import (
	"bytes"
	"encoding/json"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

// The compiled document is what export_config.py wrote from the Python gateway's own
// loaders in production mode; `export_config.py --check` fails when it is stale. This test
// pins what the Go loader makes of it.
func TestCompiledConfigLoads(t *testing.T) {
	snapshot := loadCompiled(t)
	config := snapshot.Config()
	if len(config.Lanes) < 60 || len(config.Routes) < len(config.Lanes) || len(config.RateCards) == 0 {
		t.Fatalf("%d lanes, %d routes, %d rate cards", len(config.Lanes), len(config.Routes), len(config.RateCards))
	}
	if !strings.HasPrefix(snapshot.Digest(), "sha256:") || len(snapshot.Digest()) != len("sha256:")+64 {
		t.Errorf("digest = %q", snapshot.Digest())
	}
	dream := 0
	for id, lane := range config.Lanes {
		if lane.Traits.Dream {
			dream++
			if config.Routes[lane.ActiveRoute].DreamMode != rules.DreamReserved {
				t.Errorf("Dream lane %s is not on reserved capacity", id)
			}
		}
	}
	if dream != 2 {
		t.Errorf("%d Dream lanes, want 2", dream)
	}
	if got := snapshot.Switches(); !got.OutlineExplicitCache || !got.BackgroundFlexRetry || got.DreamOnDemand || got.FlexFirstOverride {
		t.Errorf("switches with nothing set = %+v", got)
	}
}

// edited returns the compiled document with one change made to its decoded form.
func edited(t *testing.T, change func(document map[string]any)) []byte {
	t.Helper()
	decoder := json.NewDecoder(bytes.NewReader(Compiled()))
	decoder.UseNumber()
	var document map[string]any
	if err := decoder.Decode(&document); err != nil {
		t.Fatalf("decode the compiled document: %v", err)
	}
	change(document)
	out, err := json.Marshal(document)
	if err != nil {
		t.Fatalf("encode the edited document: %v", err)
	}
	return out
}

func first(document map[string]any, list string) map[string]any {
	return cast[map[string]any](cast[[]any](document[list])[0])
}

func refuses(t *testing.T, document []byte, want string) {
	t.Helper()
	if _, err := Load(document, noSwitches); err == nil || !strings.Contains(err.Error(), want) {
		t.Errorf("Load = %v, want an error containing %q", err, want)
	}
}

func TestLoadRefusesUnknownField(t *testing.T) {
	refuses(t, edited(t, func(d map[string]any) { d["objective"] = "cheapest" }), "unknown field")
	refuses(t, edited(t, func(d map[string]any) { first(d, "routes")["evidence"] = []any{} }), "unknown field")
	refuses(t, edited(t, func(d map[string]any) { cast[map[string]any](first(d, "lanes")["traits"])["dreamy"] = true }), "unknown field")
}

func TestLoadRefusesUnknownSchema(t *testing.T) {
	refuses(t, edited(t, func(d map[string]any) { d["schema"] = "gateway-policy-config/v2" }), "schema")
}

func TestLoadRefusesUnknownClosedValue(t *testing.T) {
	cases := map[string]func(d map[string]any){
		"surface": func(d map[string]any) { first(d, "lanes")["surface"] = "openai.responses" },
		"rollout.stage": func(d map[string]any) {
			cast[map[string]any](first(d, "routes")["rollout"])["stage"] = "beta"
		},
		"fallback_policy.fallback_on": func(d map[string]any) {
			cast[map[string]any](first(d, "routes")["fallback_policy"])["fallback_on"] = []any{"provider_500"}
		},
		"cache_policies.default": func(d map[string]any) {
			cast[map[string]any](d["cache_policies"])["default"] = "sometimes"
		},
		"background_flex_gate": func(d map[string]any) {
			cast[map[string]any](first(d, "lanes")["traits"])["background_flex_gate"] = "always"
		},
	}
	for field, change := range cases {
		t.Run(field, func(t *testing.T) {
			refuses(t, edited(t, change), field)
		})
	}
}

// Python reads a missing rate as zero, which would price the model as free.
func TestLoadRefusesMissingRate(t *testing.T) {
	for _, rate := range []string{"input_micro_usd_per_million", "cached_input_micro_usd_per_million", "output_micro_usd_per_million"} {
		refuses(t, edited(t, func(d map[string]any) { delete(first(d, "rate_cards"), rate) }), rate+" is required")
		refuses(t, edited(t, func(d map[string]any) { first(d, "rate_cards")[rate] = nil }), rate+" is required")
	}
	refuses(t, edited(t, func(d map[string]any) { delete(first(d, "image_rate_cards"), "micro_usd_per_image") }), "is required")
	refuses(t, edited(t, func(d map[string]any) { first(d, "rate_cards")["input_micro_usd_per_million"] = 0.5 }), "decode")
}

// Python finds a route that does not fit its lane when a request first touches it. Go
// finds it here, so the resolver has no such outcome.
func TestLoadRefusesRouteLaneMismatch(t *testing.T) {
	refuses(t, edited(t, func(d map[string]any) {
		cast[map[string]any](first(d, "routes")["capabilities"])["tools"] = true
	}), "capabilities mismatch")
	refuses(t, edited(t, func(d map[string]any) { first(d, "lanes")["active_route"] = "route.missing" }), "route not found")
	refuses(t, edited(t, func(d map[string]any) {
		routes := cast[[]any](d["routes"])
		d["routes"] = slices.Concat(routes, routes[:1])
	}), "duplicate route")
}

func TestLoadRefusesTrailingData(t *testing.T) {
	refuses(t, append(Compiled(), []byte("{}")...), "data after the document")
	refuses(t, []byte("not json"), "decode")
}

func TestDecodeBody(t *testing.T) {
	body, err := DecodeBody([]byte(`{"max_tokens": 64, "temperature": 64.0}`))
	if err != nil {
		t.Fatalf("DecodeBody: %v", err)
	}
	if body["max_tokens"] != json.Number("64") || body["temperature"] != json.Number("64.0") {
		t.Errorf("numbers were not kept as written: %v", body)
	}
	for _, bad := range []string{`[]`, `"x"`, `{} {}`, `{"a":`, ``} {
		if _, err := DecodeBody([]byte(bad)); err == nil {
			t.Errorf("DecodeBody(%q) succeeded", bad)
		}
	}
}

func TestQuestionOrder(t *testing.T) {
	cases := map[string][]string{
		`{"questions": {"zeta": {}, "alpha": {"type": "noul"}, "mid": 1}}`: {"zeta", "alpha", "mid"},
		`{"questions": {"b": 1, "a": 2, "b": 3}}`:                          {"b", "a"},
		`{"questions": []}`: nil,
		`{"state": "s"}`:    nil,
		`not json`:          nil,
	}
	for body, want := range cases {
		if got := QuestionOrder([]byte(body)); strings.Join(got, ",") != strings.Join(want, ",") {
			t.Errorf("QuestionOrder(%s) = %v, want %v", body, got, want)
		}
	}
}

// The facade must hash only when a partial canary has to place the request, and must apply
// Dream's capacity pin to the route that serves.
func TestServe(t *testing.T) {
	snapshot := loadCompiled(t)
	body, err := DecodeBody([]byte(`{"model": "omi:auto:chat-structured", "messages": [{"role": "user", "content": "hi"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	resolved, rejection := snapshot.ResolveChat(body)
	if rejection != nil {
		t.Fatalf("resolve: %+v", rejection)
	}
	serving, rejection := snapshot.Serve(resolved)
	if rejection != nil || serving.Route.ID != resolved.LastKnownGood.ID || !serving.IsLKG {
		t.Errorf("a shadow active route did not hand over to the last-known-good route: %+v %+v", serving, rejection)
	}
	resolved.Active.Rollout = rules.Rollout{Stage: rules.StageCanary, Percent: 100}
	if canary, _ := snapshot.Serve(resolved); canary.Class != rules.ServedCanary {
		t.Errorf("a full canary served as %q", canary.Class)
	}
}

func TestLoadRefusesSilentPolicyDefaults(t *testing.T) {
	for _, key := range []string{"output_budget_max_completion_tokens", "single_attempt", "flex_first_excluded", "percent"} {
		refuses(t, edited(t, func(d map[string]any) {
			target := first(d, "routes")
			switch key {
			case "single_attempt", "flex_first_excluded":
				target = cast[map[string]any](first(d, "lanes")["traits"])
			case "percent":
				target = cast[map[string]any](target["rollout"])
			}
			delete(target, key)
		}), key+" is required")
	}
	for _, key := range []string{"lanes", "routes", "rate_cards"} {
		refuses(t, edited(t, func(d map[string]any) { d[key] = nil }), "required")
	}
}
func TestBodyEncodingAndExactQuestionKey(t *testing.T) {
	if _, err := DecodeBody([]byte("{\"x\":\"\xff\"}")); err == nil {
		t.Fatal("invalid UTF-8 accepted")
	}
	raw := []byte("\xef\xbb\xbf" + `{"questions":{"a":1},"Questions":{"b":1}}`)
	if _, err := DecodeBody(raw); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(QuestionOrder(raw), []string{"a"}) {
		t.Fatal("wrong questions object")
	}
}

func TestLoadRejectsDuplicatePolicyKeys(t *testing.T) {
	doc := bytes.Replace(Compiled(), []byte(`"schema":`), []byte(`"schema":"ignored","schema":`), 1)
	refuses(t, doc, "duplicate field")
}

func TestSnapshotReturnsIndependentCopies(t *testing.T) {
	document := edited(t, func(d map[string]any) {
		for _, raw := range cast[[]any](d["routes"]) {
			cast[map[string]any](raw)["provider_options"] = map[string]any{
				"items": []any{map[string]any{"limit": json.Number("1.0")}, true},
			}
		}
	})
	snapshot, err := Load(document, lookupFrom(map[string]string{
		EnvFlexFirstLanes:    "omi:auto:memories",
		EnvReservationStates: `{"gemini-2.5-flash":"inactive"}`,
	}))
	if err != nil {
		t.Fatal(err)
	}
	encode := func(value any) string {
		t.Helper()
		data, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		return string(data)
	}
	config, switches := snapshot.Config(), snapshot.Switches()
	wantConfig, wantSwitches := encode(config), encode(switches)
	clear(switches.FlexFirstLanes)
	clear(switches.PTOverrides)
	if encode(snapshot.Switches()) != wantSwitches {
		t.Error("mutating Switches changed the snapshot")
	}

	mutateRoute := func(route rules.Route) {
		items := cast[[]any](route.ProviderOptions["items"])
		clear(cast[map[string]any](items[0]))
		items[1] = false
		clear(route.ProviderOptions)
		clear(route.Fallbacks)
		clear(route.Credential.FallbackEligible)
		clear(route.Credential.NeverFallback)
		clear(route.Fallback.FallbackOn)
		clear(route.Fallback.NeverFallbackOn)
	}
	resolved, rejection := snapshot.ResolveChat(map[string]any{
		"model":    "omi:auto:chat-structured",
		"messages": []any{map[string]any{"role": "user", "content": "hi"}},
	})
	if rejection != nil {
		t.Fatal(rejection)
	}
	mutateRoute(resolved.Active)
	clear(resolved.Lane.Credential.NeverFallback)
	if encode(snapshot.Config()) != wantConfig {
		t.Fatal("mutating ResolveChat changed the snapshot")
	}

	for _, lane := range config.Lanes {
		clear(lane.Credential.FallbackEligible)
		clear(lane.Credential.NeverFallback)
	}
	for _, route := range config.Routes {
		mutateRoute(route)
	}
	for _, table := range config.Cache.Providers {
		clear(table.Lanes)
		clear(table.Prefixes)
	}
	clear(config.Cache.Global.Lanes)
	clear(config.Cache.Global.Prefixes)
	clear(config.RateCards)
	clear(config.ImageRateCards)
	clear(config.PT.Anchors)
	clear(config.PT.ReservationModels)
	clear(config.PT.PinModels)
	clear(config.PT.InactiveDestinations)
	clear(config.Lanes)
	clear(config.Routes)
	clear(config.Cache.Providers)
	if encode(snapshot.Config()) != wantConfig {
		t.Error("mutating Config changed the snapshot")
	}
}
