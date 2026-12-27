package rules

import (
	"strings"
	"testing"
)

func message(role string, content any) map[string]any {
	return map[string]any{"role": role, "content": content}
}

func textPart(text string, marked bool) map[string]any {
	part := map[string]any{"type": "text", "text": text}
	if marked {
		part["prompt_cache_breakpoint"] = map[string]any{"mode": "explicit"}
	}
	return part
}

func encoded(value any) string {
	return EncodeJSON(value, JSONStyle{Compact: true})
}

func TestSplitPrefix(t *testing.T) {
	system, user, reply := message("system", "rules"), message("user", "question"), message("assistant", "answer")
	marked := message("user", []any{textPart("stable", true), textPart("volatile", false)})
	cases := []struct {
		name       string
		messages   []any
		seed       bool
		wantPrefix []any
		wantSuffix []any
	}{
		{"the leading system messages are the prefix", []any{system, system, user, reply}, false, []any{system, system}, []any{user, reply}},
		{"a system message after a user message is not part of the prefix", []any{system, user, system}, false, []any{system}, []any{user, system}},
		{"with no system message there is no prefix", []any{user, reply}, false, []any{}, []any{user, reply}},
		{"a seed lane adds the first user message", []any{system, user, reply}, true, []any{system, user}, []any{reply}},
		{"a seed lane does not add an assistant message", []any{system, reply, user}, true, []any{system}, []any{reply, user}},
		{
			"a marked part wins and the rest of its message starts the suffix",
			[]any{system, marked, reply}, false,
			[]any{system, message("user", []any{textPart("stable", true)})},
			[]any{message("user", []any{textPart("volatile", false)}), reply},
		},
		{
			"a marked last part leaves no empty message behind",
			[]any{message("user", []any{textPart("stable", true)}), reply}, false,
			[]any{message("user", []any{textPart("stable", true)})}, []any{reply},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			before := encoded(tc.messages)
			prefix, suffix := SplitPrefix(tc.messages, tc.seed)
			if encoded(prefix) != encoded(tc.wantPrefix) || encoded(suffix) != encoded(tc.wantSuffix) {
				t.Errorf("SplitPrefix =\n  %s\n  %s\nwant\n  %s\n  %s", encoded(prefix), encoded(suffix), encoded(tc.wantPrefix), encoded(tc.wantSuffix))
			}
			if encoded(tc.messages) != before {
				t.Error("the caller's messages were modified")
			}
		})
	}
}

func longRequest() map[string]any {
	return map[string]any{"messages": []any{
		message("system", strings.Repeat("stable instructions ", 300)), message("user", "question"),
	}}
}

func TestPlanCache(t *testing.T) {
	c := testConfig()
	lane := c.Lanes[chatLane]
	off := c
	off.Cache.Global.Lanes = map[string]CacheMode{chatLane: CacheOff}
	callerKey := longRequest()
	callerKey["prompt_cache_key"] = "caller"
	cases := []struct {
		name       string
		config     Config
		ref        ProviderRef
		request    map[string]any
		wantMode   CacheMode
		wantKey    bool
		wantOption bool
		wantMarker bool
	}{
		{"an explicit lane marks a long prefix and derives the key", c, luna(), longRequest(), CacheExplicit, true, true, true},
		{
			"a short prefix gets explicit options but no marker and no key",
			c, luna(), map[string]any{"messages": []any{message("system", "brief"), message("user", "q")}},
			CacheExplicit, false, true, false,
		},
		{"a caller that set its own key is left alone", c, luna(), callerKey, CacheExplicit, true, false, false},
		{"a model without explicit-cache fields is left alone", c, ProviderRef{Provider: openAI, Model: "gpt-5-nano"}, longRequest(), CacheExplicit, false, false, false},
		{"another provider is left alone", c, ProviderRef{Provider: anthropic, Model: "claude-haiku-5-5"}, longRequest(), CacheExplicit, false, false, false},
		{"an off lane gets explicit options with no key and no marker", off, luna(), longRequest(), CacheOff, false, true, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			before := encoded(tc.request)
			plan := PlanCache(tc.config, DefaultSwitches(), lane, tc.ref, tc.request, fakeDigest)
			_, hasKey := plan.Request["prompt_cache_key"]
			_, hasOptions := plan.Request["prompt_cache_options"]
			hasMarker := strings.Contains(encoded(plan.Request["messages"]), "prompt_cache_breakpoint")
			if plan.Decision.Mode != tc.wantMode || hasKey != tc.wantKey || hasOptions != tc.wantOption || hasMarker != tc.wantMarker {
				t.Errorf("mode %q key %v options %v marker %v; want %q %v %v %v",
					plan.Decision.Mode, hasKey, hasOptions, hasMarker, tc.wantMode, tc.wantKey, tc.wantOption, tc.wantMarker)
			}
			if encoded(tc.request) != before {
				t.Error("the caller's request was modified")
			}
		})
	}
}

// The routing key is the digest of the marked prefix and the tools, in Python's default
// json.dumps form with sorted keys, so two deployments derive the same key.
func TestPlanCacheKeyMaterial(t *testing.T) {
	c := testConfig()
	request := longRequest()
	request["tools"] = []any{map[string]any{"type": "function"}}
	plan := PlanCache(c, DefaultSwitches(), c.Lanes[chatLane], luna(), request, fakeDigest)
	key, _ := asString(plan.Request["prompt_cache_key"])
	wantPrefix := `gateway-digest([[{"content": [{"prompt_cache_breakpoint": {"mode": "explicit"}, "text": "stable instructions `
	wantSuffix := `", "type": "text"}], "role": "system"}], [{"type": "function"}]])`
	if !strings.HasPrefix(key, wantPrefix) || !strings.HasSuffix(key, wantSuffix) {
		t.Errorf("key material = %.120s … %s", key, key[max(0, len(key)-80):])
	}
}

func TestOutlineSwitchTurnsExplicitIntoImplicit(t *testing.T) {
	c := testConfig()
	lane := c.Lanes[chatLane]
	lane.Traits.OutlineCacheSwitch = true
	switches := DefaultSwitches()
	if mode := PlanCache(c, switches, lane, luna(), longRequest(), fakeDigest).Decision.Mode; mode != CacheExplicit {
		t.Errorf("switch on: mode %q, want explicit", mode)
	}
	switches.OutlineExplicitCache = false
	plan := PlanCache(c, switches, lane, luna(), longRequest(), fakeDigest)
	if _, hasOptions := plan.Request["prompt_cache_options"]; plan.Decision.Mode != CacheImplicit || hasOptions {
		t.Errorf("switch off: mode %q options %v, want implicit and no options", plan.Decision.Mode, hasOptions)
	}

	marked := map[string]any{
		"prompt_cache_key":     "caller",
		"prompt_cache_options": explicitCacheOptions(),
		"messages": []any{
			message("system", []any{textPart("instructions", true)}),
			message("user", []any{textPart("transcript", true), textPart("tail", false)}),
		},
	}
	before := encoded(marked)
	plan = PlanCache(c, switches, lane, luna(), marked, fakeDigest)
	want := map[string]any{"messages": []any{
		message("system", []any{textPart("instructions", false)}),
		message("user", []any{textPart("transcript", false), textPart("tail", false)}),
	}}
	if plan.Decision.Mode != CacheImplicit || encoded(plan.Request) != encoded(want) || encoded(marked) != before {
		t.Errorf("switch off: want implicit, unmarked copy, got %+v", plan)
	}
}

func TestScopeCacheKey(t *testing.T) {
	request := map[string]any{"prompt_cache_key": "gateway-abc", "messages": []any{}}
	owned := ScopeCacheKey(request, `["tenant-test-1","uid-test-1"]`, fakeDigest)
	if owned["prompt_cache_key"] != `digest(["[\"tenant-test-1\",\"uid-test-1\"]", "gateway-abc"])` {
		t.Errorf("owned key = %v", owned["prompt_cache_key"])
	}
	other := ScopeCacheKey(request, `["tenant-test-1","uid-test-2"]`, fakeDigest)
	if other["prompt_cache_key"] == owned["prompt_cache_key"] {
		t.Error("two owners were given the same cache key")
	}
	ownerless := ScopeCacheKey(request, "", fakeDigest)
	if _, hasKey := ownerless["prompt_cache_key"]; hasKey || ownerless["prompt_cache_options"] == nil {
		t.Errorf("an ownerless request kept a cache key: %v", ownerless)
	}
	if request["prompt_cache_key"] != "gateway-abc" {
		t.Error("the caller's request was modified")
	}
}

func TestCanaryBucket(t *testing.T) {
	messages := []any{message("user", "hello")}
	hexDigest := func(string) string { return "0000270fffffffff" }
	if got := CanaryBucket("route.x", messages, hexDigest); got != 99.99 {
		t.Errorf("digest 0x270f: bucket %v, want 99.99", got)
	}
	for _, bad := range []string{"", "xyz", "nothexnothex"} {
		if got := CanaryBucket("route.x", messages, func(string) string { return bad }); got != 100 {
			t.Errorf("digest %q: bucket %v, want 100 (outside every partial canary)", bad, got)
		}
	}
	var material string
	CanaryBucket("route.x", messages, func(m string) string { material = m; return "00000000" })
	if material != `{"messages":[{"content":"hello","role":"user"}],"route_artifact_id":"route.x"}` {
		t.Errorf("hashed material = %s", material)
	}
}
