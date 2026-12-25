package rules

import (
	"encoding/json"
	"testing"
)

func TestResolveChat(t *testing.T) {
	c := testConfig()
	onDemand := DefaultSwitches()
	onDemand.DreamOnDemand = true
	dreamBody := func(google any) map[string]any {
		body := chatBody(map[string]any{"model": dreamLane})
		if google != nil {
			body["google"] = google
		}
		return body
	}
	allowlisted := map[string]any{"dream_capacity_mode": "on_demand", "dream_owner_allowlisted": true}
	cases := []struct {
		name     string
		switches Switches
		body     map[string]any
		wantCode ErrorCode
		wantMode DreamMode
	}{
		{"a lane id resolves to its lane and both routes", DefaultSwitches(), chatBody(nil), "", DreamNone},
		{"a missing model is an invalid request", DefaultSwitches(), map[string]any{}, CodeInvalidRequest, ""},
		{"a provider model name is not a route", DefaultSwitches(), chatBody(map[string]any{"model": lunaModel}), CodeUnsupportedModel, ""},
		{"an unknown lane is not found", DefaultSwitches(), chatBody(map[string]any{"model": "omi:auto:nope"}), CodeModelNotFound, ""},
		{"an unknown parameter is refused", DefaultSwitches(), chatBody(map[string]any{"best_of": json.Number("2")}), CodeInvalidRequest, ""},
		{"Dream is reserved unless the request says otherwise", DefaultSwitches(), dreamBody(nil), "", DreamReserved},
		{"Dream on demand needs the switch", DefaultSwitches(), dreamBody(allowlisted), CodeInvalidRequest, ""},
		{"Dream on demand needs an allowlisted owner", onDemand, dreamBody(map[string]any{"dream_capacity_mode": "on_demand"}), CodeInvalidRequest, ""},
		{"Dream on demand with both is admitted", onDemand, dreamBody(allowlisted), "", DreamOnDemand},
		{"an unknown Dream capacity mode is refused", onDemand, dreamBody(map[string]any{"dream_capacity_mode": "shared"}), CodeInvalidRequest, ""},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			resolved, rejection := ResolveChat(c, tc.switches, tc.body)
			if tc.wantCode != "" {
				if rejection == nil || rejection.Code != tc.wantCode {
					t.Fatalf("rejection = %+v, want code %q", rejection, tc.wantCode)
				}
				return
			}
			if rejection != nil {
				t.Fatalf("rejected: %+v", rejection)
			}
			if resolved.Active.DreamMode != tc.wantMode || resolved.LastKnownGood.DreamMode != tc.wantMode {
				t.Errorf("Dream mode = %q and %q, want %q", resolved.Active.DreamMode, resolved.LastKnownGood.DreamMode, tc.wantMode)
			}
			if resolved.Active.ReservedCapacityOnly != (tc.wantMode == DreamReserved) {
				t.Errorf("reserved only = %v for mode %q", resolved.Active.ReservedCapacityOnly, tc.wantMode)
			}
		})
	}
}

func TestSelectServing(t *testing.T) {
	c := testConfig()
	stage := func(stage RolloutStage, percent float64) Resolved {
		resolved := testResolved()
		resolved.Active.Rollout = Rollout{Stage: stage, Percent: percent}
		return resolved
	}
	dream := Resolved{Lane: c.Lanes[dreamLane], Active: c.Routes[dreamID], LastKnownGood: c.Routes[dreamID]}
	dream.Active.Rollout = Rollout{Stage: StageShadow}
	cases := []struct {
		name      string
		resolved  Resolved
		bucket    float64
		wantRoute string
		wantClass ServingClass
		refused   bool
	}{
		{"an active route serves", stage(StageActive, 100), 0, activeID, ServedActive, false},
		{"a shadow route hands the request to the last-known-good route", stage(StageShadow, 0), 0, lkgID, ServedLKG, false},
		{"a disabled route hands the request to the last-known-good route", stage(StageDisabled, 0), 0, lkgID, ServedLKG, false},
		{"a canary serves a request below its percentage", stage(StageCanary, 25), 24.99, activeID, ServedCanary, false},
		{"a canary does not serve a request at its percentage", stage(StageCanary, 25), 25, lkgID, ServedLKG, false},
		{"a canary at zero serves nothing", stage(StageCanary, 0), 0, lkgID, ServedLKG, false},
		{"a full canary serves everything", stage(StageCanary, 100), 99.99, activeID, ServedCanary, false},
		{"a Dream route that is not active is refused, not handed over", dream, 0, "", "", true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			serving, rejection := SelectServing(tc.resolved, tc.bucket)
			if tc.refused {
				if rejection == nil || rejection.FailureClass != ReservedCapacityUnavailable {
					t.Fatalf("rejection = %+v, want reserved capacity unavailable", rejection)
				}
				return
			}
			if rejection != nil || serving.Route.ID != tc.wantRoute || serving.Class != tc.wantClass || serving.IsLKG != (tc.wantClass == ServedLKG) {
				t.Errorf("serving = %s %s lkg=%v (%+v); want %s %s", serving.Route.ID, serving.Class, serving.IsLKG, rejection, tc.wantRoute, tc.wantClass)
			}
		})
	}
}

func TestCheckCredentials(t *testing.T) {
	route := testConfig().Routes[activeID]
	promises := route
	promises.Credential.AllowBYOKToOmiPaidFallback = true
	cases := []struct {
		name    string
		route   Route
		mode    CredentialMode
		source  CredentialSource
		refused bool
	}{
		{"Omi-paid credentials on an Omi-paid route", route, OmiPaid, OmiManaged, false},
		{"a service-forwarded BYOK key on an Omi-paid route", route, BYOK, ServiceForwardedBYOK, false},
		{"a BYOK key from any other source on an Omi-paid route", route, BYOK, InternalKeyReference, true},
		{"a forwarded BYOK key on a route that promises an Omi-paid fallback", promises, BYOK, ServiceForwardedBYOK, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if rejection := CheckCredentials(tc.route, tc.mode, tc.source); (rejection != nil) != tc.refused {
				t.Errorf("rejection = %+v, want refused %v", rejection, tc.refused)
			}
		})
	}
}

func TestValidateChatLeavesTheBodyUnchanged(t *testing.T) {
	c := testConfig()
	body := chatBody(map[string]any{"messages": []any{map[string]any{"role": "assistant", "content": nil}}})
	before := EncodeJSON(body, JSONStyle{})
	request, rejection := ValidateChat(body, c.Lanes[chatLane])
	if rejection != nil {
		t.Fatalf("rejected: %+v", rejection)
	}
	filled, _ := asObject(request.Messages[0])
	if filled["content"] != "" {
		t.Errorf("an assistant message with no content was not given an empty one: %v", filled)
	}
	if EncodeJSON(body, JSONStyle{}) != before {
		t.Error("the caller's body was modified")
	}
}

func TestUsageNormalisationBoundsHugeCounts(t *testing.T) {
	huge := json.Number("99999999999999999999999999")
	meta := OpenAIUsage(map[string]any{"usage": map[string]any{"prompt_tokens": huge, "completion_tokens": huge}}, false)
	if !meta.HasUsage || meta.Usage.PromptTokens != maxCount || meta.Usage.TotalTokens != 2*maxCount {
		t.Errorf("usage = %+v, want counts held at the bound", meta.Usage)
	}
	if meta.BillableUsageComplete {
		t.Error("a count beyond the supported range was reported as complete")
	}
}

func TestLargeCallerCapIsNeverReplacedByRouteDefault(t *testing.T) {
	for _, n := range []json.Number{"1000000000000000001", "9223372036854775808"} {
		out, b := ApplyOutputBudget(map[string]any{"max_tokens": n}, 512)
		if _, added := out["max_completion_tokens"]; added || b.Source != BudgetFromCaller || OutputBudgetBucket(b) != "gt_8192" {
			t.Fatal(out, b)
		}
	}
}
