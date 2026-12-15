package rules

// Provider names the rules compare against.
const (
	openAI    = "openai"
	gemini    = "gemini"
	anthropic = "anthropic"
	flexTier  = "flex"
)

// CacheStatus says what the provider reported about reading its prompt cache.
type CacheStatus string

// The cache statuses.
const (
	CacheHit            CacheStatus = "hit"
	CachePartialHit     CacheStatus = "partial_hit"
	CacheMiss           CacheStatus = "miss"
	CacheNoReadObserved CacheStatus = "no_cache_read_observed"
	CacheNotRequested   CacheStatus = "not_requested"
	CacheNotReported    CacheStatus = "not_reported"
	CacheNotApplicable  CacheStatus = "not_applicable"
)

// UsageUnit is what a provider billed in. Only tokens and images have rates.
type UsageUnit string

// The priced units.
const (
	UnitTokens UsageUnit = "tokens"
	UnitImages UsageUnit = "images"
)

// maxCount bounds one normalised count so that sums of a few counts stay inside int64.
// The cost rule refuses anything above maxTokens, far below this.
const maxCount int64 = 1 << 60

// Usage is the billable units one provider attempt reported, in one shape for every provider.
type Usage struct {
	PromptTokens        int64
	CachedInputTokens   int64
	UncachedInputTokens int64
	OutputTokens        int64
	ReasoningTokens     int64
	// OutputIncludesReasoning is true when OutputTokens already counts the reasoning tokens
	// (OpenAI); Vertex reports thought tokens beside candidate output.
	OutputIncludesReasoning bool
	ToolUsePromptTokens     int64
	CacheWriteTokens        int64
	// CacheWriteTTL is "", "5m", "30m", "1h" or "mixed".
	CacheWriteTTL            string
	CacheStorageTokenSeconds int64
	// CacheUsageIncomplete is true when a cache operation's own usage was not reported.
	CacheUsageIncomplete bool
	TotalTokens          int64
	CacheStatus          CacheStatus
	Unit                 UsageUnit
	ImageCount           int64
	ImageSize            string
	ImageQuality         string
}

// BillableOutputTokens is the output billed at the output rate.
func (u Usage) BillableOutputTokens() int64 {
	if u.OutputIncludesReasoning {
		return u.OutputTokens
	}
	return u.OutputTokens + u.ReasoningTokens
}

// ImageUsage is the usage of an image generation request.
func ImageUsage(count int64, size, quality string) Usage {
	return Usage{
		CacheStatus: CacheNotApplicable, Unit: UnitImages, ImageCount: max(count, 0),
		ImageSize: pyTrim(size), ImageQuality: pyTrim(quality),
	}
}

// Completeness is a three-way answer: a check that was not made is not a failed check.
type Completeness uint8

// The completeness answers.
const (
	// NotChecked means the provider family has no such check, or reported no usage.
	NotChecked Completeness = iota
	Incomplete
	Complete
)

func completeness(ok bool) Completeness {
	if ok {
		return Complete
	}
	return Incomplete
}

// ResponseMetadata is what one provider response says about itself.
type ResponseMetadata struct {
	Usage Usage
	// HasUsage is false when the response reported no usage counts at all.
	HasUsage           bool
	ProviderResponseID string
	ActualModelVersion string
	TrafficType        string
	// BillableUsageComplete is true when every raw count was a well-formed, consistent
	// integer before normalisation (OpenAI only).
	BillableUsageComplete bool
	TokenUsage            Completeness
}

func count(v any) int64 {
	return min(nonNegativeInt(v), maxCount)
}

func cacheStatus(promptTokens, cachedTokens int64, requested, reported bool) CacheStatus {
	switch {
	case cachedTokens > 0 && promptTokens > 0 && cachedTokens >= promptTokens:
		return CacheHit
	case cachedTokens > 0:
		return CachePartialHit
	case !reported:
		return CacheNotReported
	case requested:
		return CacheMiss
	}
	return CacheNoReadObserved
}

// OpenAIUsage reads the usage of an OpenAI-shaped response. cacheRequested says whether
// the request asked for prompt caching.
func OpenAIUsage(response map[string]any, cacheRequested bool) ResponseMetadata {
	meta := ResponseMetadata{
		ProviderResponseID: trimmedOrEmpty(response["id"]),
		TrafficType:        trimmedOrEmpty(response["service_tier"]),
	}
	raw, ok := asObject(response["usage"])
	if !ok {
		return meta
	}
	meta.ActualModelVersion = trimmedOrEmpty(response["model"])
	if !hasAny(raw, "prompt_tokens", "input_tokens", "completion_tokens", "output_tokens", "total_tokens") {
		return meta
	}
	meta.Usage, meta.HasUsage = openAIUsage(raw, cacheRequested), true
	meta.BillableUsageComplete = CompleteOpenAIBillableUsage(raw)
	return meta
}

func openAIUsage(raw map[string]any, cacheRequested bool) Usage {
	prompt := count(field(raw, "prompt_tokens", "input_tokens"))
	output := count(field(raw, "completion_tokens", "output_tokens"))
	details, hasDetails := asObject(field(raw, "prompt_tokens_details", "input_tokens_details"))
	cached := min(prompt, count(details["cached_tokens"]))
	cacheWrite := count(details["cache_write_tokens"])
	completion, _ := asObject(field(raw, "completion_tokens_details", "output_tokens_details"))
	total := count(raw["total_tokens"])
	if total == 0 {
		// OpenAI counts reasoning inside completion tokens, so an omitted total is
		// prompt plus completion.
		total = prompt + output
	}
	_, cachedReported := details["cached_tokens"]
	usage := Usage{
		PromptTokens:      prompt,
		CachedInputTokens: cached,
		// OpenAI counts cache-write tokens inside prompt tokens; they are billed at the
		// write rate, not the input rate.
		UncachedInputTokens:     max(prompt-cached-cacheWrite, 0),
		OutputTokens:            output,
		ReasoningTokens:         count(completion["reasoning_tokens"]),
		OutputIncludesReasoning: true,
		CacheWriteTokens:        cacheWrite,
		TotalTokens:             total,
		CacheStatus:             cacheStatus(prompt, cached, cacheRequested, hasDetails && cachedReported),
		Unit:                    UnitTokens,
	}
	if cacheWrite != 0 {
		usage.CacheWriteTTL = "30m"
	}
	return usage
}

// optionalCount reads object[key] as a non-negative integer literal; an absent key is zero.
func optionalCount(object map[string]any, key string) (int64, bool) {
	value, present := object[key]
	if !present {
		return 0, true
	}
	return strictNonNegativeInt(value)
}

// optionalDetails reads a details object under either name; when neither key is present
// it is empty. A present key that is not an object is malformed.
func optionalDetails(raw map[string]any, first, second string) (map[string]any, bool) {
	if !hasAny(raw, first, second) {
		return map[string]any{}, true
	}
	return asObject(field(raw, first, second))
}

func aliasesAgree(raw map[string]any, want int64, names ...string) bool {
	for _, name := range names {
		value, present := raw[name]
		if !present {
			continue
		}
		if got, ok := asInt(value); !ok || got != want {
			return false
		}
	}
	return true
}

// CompleteOpenAIBillableUsage reports whether the raw OpenAI usage is well formed: integer
// counts, aliases that agree, a total that adds up, and cache and reasoning counts that fit
// inside the counts they are part of.
func CompleteOpenAIBillableUsage(raw map[string]any) bool {
	input, inputOK := strictNonNegativeInt(field(raw, "prompt_tokens", "input_tokens"))
	output, outputOK := strictNonNegativeInt(field(raw, "completion_tokens", "output_tokens"))
	if !inputOK || !outputOK {
		return false
	}
	if !aliasesAgree(raw, input, "prompt_tokens", "input_tokens") ||
		!aliasesAgree(raw, output, "completion_tokens", "output_tokens") ||
		!aliasesAgree(raw, input+output, "total_tokens") {
		return false
	}
	details, detailsOK := optionalDetails(raw, "prompt_tokens_details", "input_tokens_details")
	outputDetails, outputDetailsOK := optionalDetails(raw, "completion_tokens_details", "output_tokens_details")
	if !detailsOK || !outputDetailsOK {
		return false
	}
	cached, cachedOK := optionalCount(details, "cached_tokens")
	written, writtenOK := optionalCount(details, "cache_write_tokens")
	reasoning, reasoningOK := optionalCount(outputDetails, "reasoning_tokens")
	if !cachedOK || !writtenOK || !reasoningOK {
		return false
	}
	return cached <= input-written && reasoning <= output
}

func requiredCount(object map[string]any, key string) bool {
	_, ok := strictNonNegativeInt(object[key])
	return ok
}

func optionalCountOK(object map[string]any, key string) bool {
	_, ok := optionalCount(object, key)
	return ok
}

// VertexUsage reads the usage of a Vertex generateContent response.
func VertexUsage(response map[string]any) ResponseMetadata {
	meta := ResponseMetadata{
		ProviderResponseID: trimmedOrEmpty(response["responseId"]),
		ActualModelVersion: trimmedOrEmpty(response["modelVersion"]),
		TrafficType:        trimmedOrEmpty(response["trafficType"]),
	}
	raw, ok := asObject(response["usageMetadata"])
	if !ok || !hasAny(raw, "promptTokenCount", "cachedContentTokenCount", "candidatesTokenCount",
		"thoughtsTokenCount", "toolUsePromptTokenCount", "totalTokenCount") {
		return meta
	}
	prompt := count(raw["promptTokenCount"])
	cached := min(prompt, count(raw["cachedContentTokenCount"]))
	candidates := count(raw["candidatesTokenCount"])
	thoughts := count(raw["thoughtsTokenCount"])
	total := count(raw["totalTokenCount"])
	if total == 0 {
		total = prompt + candidates + thoughts
	}
	_, cachedReported := raw["cachedContentTokenCount"]
	meta.HasUsage = true
	meta.Usage = Usage{
		PromptTokens:        prompt,
		CachedInputTokens:   cached,
		UncachedInputTokens: max(prompt-cached, 0),
		OutputTokens:        candidates,
		ReasoningTokens:     thoughts,
		ToolUsePromptTokens: count(raw["toolUsePromptTokenCount"]),
		TotalTokens:         total,
		CacheStatus:         cacheStatus(prompt, cached, false, cachedReported),
		Unit:                UnitTokens,
	}
	meta.TokenUsage = completeness(requiredCount(raw, "promptTokenCount") && requiredCount(raw, "candidatesTokenCount") &&
		optionalCountOK(raw, "thoughtsTokenCount") && optionalCountOK(raw, "toolUsePromptTokenCount"))
	return meta
}

// AnthropicUsage reads the usage of an Anthropic messages response. cacheWriteTTL is the
// TTL the request asked for ("" when it asked for none); it is recorded only when the
// response reports a cache write.
func AnthropicUsage(response map[string]any, cacheRequested bool, cacheWriteTTL string) ResponseMetadata {
	meta := ResponseMetadata{
		ProviderResponseID: trimmedOrEmpty(response["id"]),
		ActualModelVersion: trimmedOrEmpty(response["model"]),
	}
	raw, ok := asObject(response["usage"])
	if !ok || !hasAny(raw, "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens") {
		return meta
	}
	uncached := count(raw["input_tokens"])
	cached := count(raw["cache_read_input_tokens"])
	cacheWrite := count(raw["cache_creation_input_tokens"])
	output := count(raw["output_tokens"])
	_, cachedReported := raw["cache_read_input_tokens"]
	meta.HasUsage = true
	meta.Usage = Usage{
		PromptTokens:        uncached + cached,
		CachedInputTokens:   cached,
		UncachedInputTokens: uncached,
		OutputTokens:        output,
		CacheWriteTokens:    cacheWrite,
		TotalTokens:         uncached + cached + output,
		CacheStatus:         cacheStatus(uncached+cached, cached, cacheRequested, cachedReported),
		Unit:                UnitTokens,
	}
	if cacheWrite != 0 {
		meta.Usage.CacheWriteTTL = cacheWriteTTL
	}
	meta.TokenUsage = completeness(requiredCount(raw, "input_tokens") && requiredCount(raw, "output_tokens") &&
		optionalCountOK(raw, "cache_read_input_tokens") && optionalCountOK(raw, "cache_creation_input_tokens"))
	return meta
}

// CacheRequestedForOpenAI reports whether an OpenAI request asks for prompt caching: it
// carries a cache key, and in explicit mode it also marks a breakpoint.
func CacheRequestedForOpenAI(request map[string]any) bool {
	if _, ok := nonBlank(request["prompt_cache_key"]); !ok {
		return false
	}
	if !isExplicitCacheOptions(request["prompt_cache_options"]) {
		return true
	}
	messages, _ := asList(request["messages"])
	for _, raw := range messages {
		message, _ := asObject(raw)
		parts, _ := asList(message["content"])
		for _, rawPart := range parts {
			if part, ok := asObject(rawPart); ok && isExplicitBreakpoint(part["prompt_cache_breakpoint"]) {
				return true
			}
		}
	}
	return false
}

// walkCacheControls calls visit for every object in value that has a cache_control key.
func walkCacheControls(value any, visit func(control any)) {
	switch typed := value.(type) {
	case map[string]any:
		if control, present := typed["cache_control"]; present {
			visit(control)
		}
		for _, child := range typed {
			walkCacheControls(child, visit)
		}
	case []any:
		for _, child := range typed {
			walkCacheControls(child, visit)
		}
	}
}

// AnthropicCacheRequest reports whether an Anthropic request marks anything for caching,
// and the TTL of its cache writes: "5m", "1h", "mixed" when it asks for both, or "" when no
// marker carries cache options. A marker with no recognised TTL counts as "5m".
func AnthropicCacheRequest(request map[string]any) (requested bool, writeTTL string) {
	var short, long bool
	walkCacheControls(request, func(control any) {
		requested = true
		options, ok := asObject(control)
		if !ok {
			return
		}
		if options["ttl"] == "1h" {
			long = true
		} else {
			short = true
		}
	})
	switch {
	case short && long:
		return requested, "mixed"
	case long:
		return requested, "1h"
	case short:
		return requested, "5m"
	}
	return requested, ""
}
