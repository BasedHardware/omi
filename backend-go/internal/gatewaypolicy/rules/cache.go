package rules

import (
	"maps"
	"slices"
	"strconv"
	"strings"
)

const (
	// explicitCacheFamily is the OpenAI model family that keeps explicit-cache request
	// fields (utils/llm/model_config.py uses_explicit_cache_and_chat_sanitizer). The Luna
	// model keeps them too and is compared exactly.
	explicitCacheFamily = "gpt-5.6"
	// explicitCacheMinimumTokens is the smallest prefix worth an explicit cache write.
	explicitCacheMinimumTokens = 1024
	charactersPerToken         = 4
	canaryBuckets              = 10000
	canaryBucketsPerPercent    = 100.0
	canaryDigestChars          = 8
)

func lookupCache(table CacheTable, lane string) (CacheMode, bool) {
	if mode, ok := table.Lanes[lane]; ok {
		return mode, true
	}
	for _, entry := range table.Prefixes {
		if strings.HasPrefix(lane, entry.Prefix) {
			return entry.Mode, true
		}
	}
	return "", false
}

// LaneCachePolicy is the cache mode a lane gets from a provider. The first match wins: the
// provider's entry for the lane, the provider's prefixes in declared order, the lane's
// entry, the prefixes in declared order, the default. provider is "" when there is none.
func LaneCachePolicy(c CachePolicies, lane, provider string) CacheMode {
	if provider != "" {
		if mode, ok := lookupCache(c.Providers[provider], lane); ok {
			return mode
		}
	}
	if mode, ok := lookupCache(c.Global, lane); ok {
		return mode
	}
	return c.Default
}

func deepCopy(value any) any {
	switch typed := value.(type) {
	case []any:
		return copyList(typed)
	case map[string]any:
		out := make(map[string]any, len(typed))
		for key, item := range typed {
			out[key] = deepCopy(item)
		}
		return out
	}
	return value
}

func copyList(items []any) []any {
	out := make([]any, 0, len(items))
	for _, item := range items {
		out = append(out, deepCopy(item))
	}
	return out
}

// withContent is a copy of message whose content is a copy of parts.
func withContent(message map[string]any, parts []any) map[string]any {
	out, _ := asObject(deepCopy(message))
	out["content"] = copyList(parts)
	return out
}

// markedBoundary finds the first content part that carries a cache breakpoint.
func markedBoundary(messages []any) (messageIndex, partIndex int, found bool) {
	for index, raw := range messages {
		message, _ := asObject(raw)
		parts, _ := asList(message["content"])
		for part, rawPart := range parts {
			if object, ok := asObject(rawPart); ok {
				if _, marked := object["prompt_cache_breakpoint"]; marked {
					return index, part, true
				}
			}
		}
	}
	return 0, 0, false
}

func hasRole(raw any, role string) bool {
	message, ok := asObject(raw)
	return ok && message["role"] == role
}

// SplitPrefix divides messages into the cacheable prefix and the rest; both are copies.
// A part the caller marked wins: the prefix ends with that part, and the rest of the
// message's parts start the suffix as a message of the same role. Otherwise the prefix is
// the leading system messages, plus the first user message when seed is true. Messages are
// never reordered and no empty message is made.
func SplitPrefix(messages []any, seed bool) (prefix, suffix []any) {
	if index, part, found := markedBoundary(messages); found {
		message, _ := asObject(messages[index])
		parts, _ := asList(message["content"])
		prefix = append(copyList(messages[:index]), withContent(message, parts[:part+1]))
		suffix = copyList(messages[index+1:])
		if rest := parts[part+1:]; len(rest) > 0 {
			suffix = append([]any{withContent(message, rest)}, suffix...)
		}
		return prefix, suffix
	}
	boundary := 0
	for boundary < len(messages) && hasRole(messages[boundary], "system") {
		boundary++
	}
	if seed && boundary < len(messages) && hasRole(messages[boundary], "user") {
		boundary++
	}
	return copyList(messages[:boundary]), copyList(messages[boundary:])
}

// EstimatedPrefixTokens estimates the tokens of a prefix and the tools sent with it: the
// characters of their compact JSON divided by four. The provider's own minimum is the
// authority; this only decides whether marking is worth trying.
func EstimatedPrefixTokens(prefix []any, tools any) int64 {
	return codePoints(EncodeJSON([]any{prefix, tools}, JSONStyle{Compact: true})) / charactersPerToken
}

// KeepsExplicitCacheFields reports whether requests to this provider and model carry the
// explicit-cache fields at all.
func KeepsExplicitCacheFields(pt PTPolicy, provider, model string) bool {
	return provider == openAI && model != "" && (strings.HasPrefix(model, explicitCacheFamily) || model == pt.LunaModel)
}

// CacheDecision is what the cache policy decided for one provider request.
type CacheDecision struct {
	Lane string
	Mode CacheMode
	// PrefixTokens is the estimated size of the cacheable prefix; 0 when there is none.
	PrefixTokens int64
	// Seed is true when the lane's first user message belongs to the prefix.
	Seed bool
}

// CachePlan is the decision and the request to send on. Request is the caller's own map
// when the policy changed nothing, and a copy otherwise.
type CachePlan struct {
	Decision CacheDecision
	Request  map[string]any
}

func explicitCacheOptions() map[string]any {
	return map[string]any{"mode": "explicit", "ttl": "30m"}
}

func explicitBreakpoint() map[string]any {
	return map[string]any{"mode": "explicit"}
}

// stripCache is the "off" mode: explicit options with no key and no breakpoint, so the
// provider neither reads nor writes a cache for this request.
func stripCache(request map[string]any) map[string]any {
	out := maps.Clone(request)
	out["prompt_cache_options"] = explicitCacheOptions()
	delete(out, "prompt_cache_key")
	messages, ok := request["messages"].([]any)
	if !ok {
		return out
	}
	stripped := copyList(messages)
	for _, raw := range stripped {
		message, _ := asObject(raw)
		parts, _ := asList(message["content"])
		for _, rawPart := range parts {
			if part, isObject := asObject(rawPart); isObject {
				delete(part, "prompt_cache_breakpoint")
			}
		}
	}
	out["messages"] = stripped
	return out
}

// markPrefixEnd puts an explicit breakpoint on the last part of the prefix's last message.
func markPrefixEnd(prefix []any) {
	last, _ := asObject(prefix[len(prefix)-1])
	switch content := last["content"].(type) {
	case string:
		last["content"] = []any{map[string]any{"type": "text", "text": content, "prompt_cache_breakpoint": explicitBreakpoint()}}
	case []any:
		if len(content) == 0 {
			return
		}
		if part, ok := asObject(content[len(content)-1]); ok {
			part["prompt_cache_breakpoint"] = explicitBreakpoint()
		}
	}
}

// PlanCache applies the lane's cache policy to a provider request.
//
// Only OpenAI models that keep explicit-cache fields are changed. Off strips every marker
// and the key. A caller that set its own options or key is left alone. Explicit sets the
// explicit options and, when the prefix is estimated at 1024 tokens or more, marks the end
// of the prefix and derives the routing key from the prefix and the tools.
func PlanCache(c Config, sw Switches, lane Lane, ref ProviderRef, request map[string]any, digest Digest) CachePlan {
	mode := LaneCachePolicy(c.Cache, lane.ID, ref.Provider)
	outlineDisabled := lane.Traits.OutlineCacheSwitch && mode == CacheExplicit && !sw.OutlineExplicitCache
	if outlineDisabled {
		mode = CacheImplicit
	}
	messages, _ := asList(request["messages"])
	prefix, suffix := SplitPrefix(messages, lane.Traits.CacheSeed)
	var estimate int64
	if len(prefix) > 0 {
		estimate = EstimatedPrefixTokens(prefix, request["tools"])
	}
	plan := CachePlan{
		Decision: CacheDecision{Lane: lane.ID, Mode: mode, PrefixTokens: estimate, Seed: lane.Traits.CacheSeed},
		Request:  request,
	}
	if outlineDisabled && ref.Provider == "openai" {
		plan.Request = stripCache(request)
		delete(plan.Request, "prompt_cache_options")
		return plan
	}
	if !KeepsExplicitCacheFields(c.PT, ref.Provider, ref.Model) {
		return plan
	}
	switch mode {
	case CacheOff:
		plan.Request = stripCache(request)
		return plan
	case CacheImplicit:
		return plan
	case CacheExplicit:
	}
	if request["prompt_cache_options"] != nil || request["prompt_cache_key"] != nil {
		return plan
	}
	out := maps.Clone(request)
	out["prompt_cache_options"] = explicitCacheOptions()
	plan.Request = out
	if len(prefix) == 0 || estimate < explicitCacheMinimumTokens {
		return plan
	}
	markPrefixEnd(prefix)
	out["prompt_cache_key"] = "gateway-" + digest(EncodeJSON([]any{prefix, request["tools"]}, JSONStyle{ASCII: true}))
	out["messages"] = slices.Concat(prefix, suffix)
	return plan
}

// ScopeCacheKey binds a request's cache routing key to its owner, so two owners never
// share a provider cache. A request with no owner loses its key and is sent with explicit
// options, which without a key means no cache. owner is "" when there is none.
func ScopeCacheKey(request map[string]any, owner string, digest Digest) map[string]any {
	key, ok := request["prompt_cache_key"].(string)
	if !ok {
		return request
	}
	out := maps.Clone(request)
	if owner != "" {
		out["prompt_cache_key"] = digest(EncodeJSON([]any{owner, key}, JSONStyle{ASCII: true}))
		return out
	}
	delete(out, "prompt_cache_key")
	out["prompt_cache_options"] = explicitCacheOptions()
	return out
}

// CacheOwnerScope names the owner of a cache: the tenant and the authenticated user
// together. A request with no user has no owner and the result is "".
func CacheOwnerScope(tenantID string, hasTenant bool, userUID string) string {
	if userUID == "" {
		return ""
	}
	var tenant any
	if hasTenant {
		tenant = tenantID
	}
	return EncodeJSON([]any{tenant, userUID}, JSONStyle{Compact: true, ASCII: true})
}

// CanaryBucket is a request's stable position in [0, 100) for a canary route: the same
// messages on the same route always land in the same place, so a retry is served by the
// route that served the first try. A digest that is not hexadecimal lands at 100, outside
// every partial canary.
func CanaryBucket(routeID string, messages []any, digest Digest) float64 {
	material := EncodeJSON(map[string]any{"route_artifact_id": routeID, "messages": messages}, JSONStyle{Compact: true, ASCII: true})
	sum := digest(material)
	if len(sum) < canaryDigestChars {
		return canaryFull
	}
	value, err := strconv.ParseUint(sum[:canaryDigestChars], 16, 32)
	if err != nil {
		return canaryFull
	}
	return float64(value%canaryBuckets) / canaryBucketsPerPercent
}
