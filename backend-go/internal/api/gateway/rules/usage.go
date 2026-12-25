package rules

import (
	"math"
	"strconv"
)

// CacheStatus says what a provider reported about prompt-cache reads.
type CacheStatus string

// The cache statuses. The values are ledger text shared with Python.
const (
	CacheHit            CacheStatus = "hit"
	CachePartialHit     CacheStatus = "partial_hit"
	CacheMiss           CacheStatus = "miss"
	CacheNoReadObserved CacheStatus = "no_cache_read_observed"
	CacheNotRequested   CacheStatus = "not_requested"
	CacheNotReported    CacheStatus = "not_reported"
	CacheNotApplicable  CacheStatus = "not_applicable"
)

// UsageStatus says how much is known about what an attempt consumed.
type UsageStatus string

// The usage statuses. Indeterminate means the provider may have charged and the amount is
// unknown: it is never priced as zero.
const (
	UsageConfirmed     UsageStatus = "confirmed"
	UsageNotReported   UsageStatus = "not_reported"
	UsageIndeterminate UsageStatus = "indeterminate"
)

// Usage is the billable units of one provider attempt, normalised across providers.
type Usage struct {
	PromptTokens            int64
	CachedInputTokens       int64
	UncachedInputTokens     int64
	OutputTokens            int64
	ReasoningTokens         int64
	OutputIncludesReasoning bool
	ToolUsePromptTokens     int64
	CacheWriteTokens        int64
	// CacheWriteTTL is "30m" when cache-write tokens were reported, else empty (stored null).
	CacheWriteTTL string
	TotalTokens   int64
	CacheStatus   CacheStatus
}

// Receipt is what a provider's response says about itself: usage when reported, and the
// identifiers the ledger keeps. An empty string field is stored as null.
type Receipt struct {
	Usage    Usage
	HasUsage bool
	// Complete is true when the raw usage counts are present, typed and consistent.
	Complete     bool
	ResponseID   string
	ModelVersion string
	TrafficType  string
}

// ChatReceipt reads an OpenAI-compatible chat completion's usage. cacheRequested is whether
// the request asked for prompt caching, which decides "miss" against "no read observed".
func ChatReceipt(response Value, cacheRequested bool) Receipt {
	receipt := Receipt{ResponseID: stripped(response, "id"), TrafficType: stripped(response, "service_tier")}
	raw, _ := response.Get("usage")
	if raw.Kind != KindObject {
		return receipt
	}
	receipt.ModelVersion = stripped(response, "model")
	if !hasAny(raw, "prompt_tokens", "input_tokens", "completion_tokens", "output_tokens", "total_tokens") {
		return receipt
	}
	receipt.Usage, receipt.HasUsage = chatUsage(raw, cacheRequested), true
	receipt.Complete = completeChatUsage(raw)
	return receipt
}

func chatUsage(raw Value, cacheRequested bool) Usage {
	prompt := count(first(raw, "prompt_tokens", "input_tokens"))
	output := count(first(raw, "completion_tokens", "output_tokens"))
	details := first(raw, "prompt_tokens_details", "input_tokens_details")
	cachedField, cachedReported := details.Get("cached_tokens")
	cached := min(prompt, count(cachedField))
	written, _ := details.Get("cache_write_tokens")
	cacheWrite := count(written)
	reasoningField, _ := first(raw, "completion_tokens_details", "output_tokens_details").Get("reasoning_tokens")
	totalField, _ := raw.Get("total_tokens")
	total := count(totalField)
	if total == 0 {
		// Reasoning tokens are a subset of completion tokens here, so an omitted total is
		// prompt plus completion.
		total = prompt + min(output, math.MaxInt64-prompt)
	}
	usage := Usage{
		PromptTokens: prompt, CachedInputTokens: cached,
		// Cache-write tokens are inside prompt_tokens; their own rate replaces the input rate.
		UncachedInputTokens: max(prompt-cached-cacheWrite, 0),
		OutputTokens:        output, ReasoningTokens: count(reasoningField), OutputIncludesReasoning: true,
		CacheWriteTokens: cacheWrite, TotalTokens: total,
		CacheStatus: cacheStatus(prompt, cached, cacheRequested, cachedReported),
	}
	if cacheWrite > 0 {
		usage.CacheWriteTTL = "30m"
	}
	return usage
}

func cacheStatus(prompt, cached int64, requested, reported bool) CacheStatus {
	switch {
	case cached > 0 && prompt > 0 && cached >= prompt:
		return CacheHit
	case cached > 0:
		return CachePartialHit
	case !reported:
		return CacheNotReported
	case requested:
		return CacheMiss
	}
	return CacheNoReadObserved
}

// completeChatUsage checks the raw counts before lenient normalisation hides a defect:
// both sides present as non-negative ints, aliases agreeing, the total adding up, and the
// detail counts inside their parents.
func completeChatUsage(raw Value) bool {
	input, inputOK := strictCount(first(raw, "prompt_tokens", "input_tokens"))
	output, outputOK := strictCount(first(raw, "completion_tokens", "output_tokens"))
	if !inputOK || !outputOK || input > math.MaxInt64-output {
		return false
	}
	if !aliasesAgree(raw, input, "prompt_tokens", "input_tokens") ||
		!aliasesAgree(raw, output, "completion_tokens", "output_tokens") {
		return false
	}
	if total, has := raw.Get("total_tokens"); has {
		if value, ok := strictCount(total); !ok || value != input+output {
			return false
		}
	}
	details, hasDetails := firstPresent(raw, "prompt_tokens_details", "input_tokens_details")
	outputDetails, hasOutput := firstPresent(raw, "completion_tokens_details", "output_tokens_details")
	if (hasDetails && details.Kind != KindObject) || (hasOutput && outputDetails.Kind != KindObject) {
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

func aliasesAgree(raw Value, want int64, names ...string) bool {
	for _, name := range names {
		field, has := raw.Get(name)
		if !has {
			continue
		}
		if value, ok := strictCount(field); !ok || value != want {
			return false
		}
	}
	return true
}

// EmbeddingReceipt reads an embeddings response's usage. An embedding has input units only.
func EmbeddingReceipt(response Value) Receipt {
	raw, _ := response.Get("usage")
	promptField, _ := raw.Get("prompt_tokens")
	totalField, hasTotal := raw.Get("total_tokens")
	prompt, total := positive(promptField), positive(totalField)
	receipt := Receipt{HasUsage: true, Usage: Usage{
		PromptTokens: prompt, UncachedInputTokens: prompt, TotalTokens: total, CacheStatus: CacheNotReported,
	}}
	strictPrompt, promptOK := strictCount(promptField)
	strictTotal, totalOK := strictPrompt, promptOK
	if hasTotal {
		strictTotal, totalOK = strictCount(totalField)
	}
	receipt.Complete = promptOK && totalOK && strictTotal == strictPrompt
	return receipt
}

// CacheRequested reports whether an OpenAI-compatible request asked for prompt caching: a
// non-blank routing key, and for explicit mode at least one marked breakpoint.
func CacheRequested(request Value) bool {
	key, _ := request.Get("prompt_cache_key")
	if key.Kind != KindString || PyStrip(key.Str) == "" {
		return false
	}
	options, _ := request.Get("prompt_cache_options")
	if !isExactly(options, "mode", "explicit", "ttl", "30m") {
		return true
	}
	messages, _ := request.Get("messages")
	for _, message := range messages.Arr {
		content, _ := message.Get("content")
		for _, part := range content.Arr {
			if marker, _ := part.Get("prompt_cache_breakpoint"); isExactly(marker, "mode", "explicit") {
				return true
			}
		}
	}
	return false
}

// ChatCacheMode is the cache mode recorded for a successful OpenAI-compatible chat call:
// explicit when the request both opted in and marked a breakpoint, none when it opted in
// without one, implicit (the provider's automatic caching) otherwise.
func ChatCacheMode(request Value) string {
	options, has := request.Get("prompt_cache_options")
	truthy := has && options.Kind != KindNull && (options.Kind != KindObject || len(options.Obj) > 0)
	switch {
	case truthy && CacheRequested(request):
		return "explicit"
	case truthy:
		return "none"
	}
	return "implicit"
}

// isExactly reports whether v is an object with exactly the given string members.
func isExactly(v Value, pairs ...string) bool {
	if v.Kind != KindObject || len(v.Obj) != len(pairs)/2 {
		return false
	}
	for i := 0; i+1 < len(pairs); i += 2 {
		field, _ := v.Get(pairs[i])
		if field.Kind != KindString || field.Str != pairs[i+1] {
			return false
		}
	}
	return true
}

func stripped(v Value, key string) string {
	field, _ := v.Get(key)
	if field.Kind != KindString {
		return ""
	}
	return PyStrip(field.Str)
}

func hasAny(v Value, keys ...string) bool {
	for _, key := range keys {
		if _, has := v.Get(key); has {
			return true
		}
	}
	return false
}

// first returns the first named member that is present, as dict.get(a, dict.get(b)) does.
func first(v Value, names ...string) Value {
	found, _ := firstPresent(v, names...)
	return found
}

func firstPresent(v Value, names ...string) (Value, bool) {
	for _, name := range names {
		if field, has := v.Get(name); has {
			return field, true
		}
	}
	return Value{}, false
}

// count is Python's lenient _nonnegative_int: an int or float clamped at zero, anything
// else zero. A float is truncated toward zero, as int(float) does.
func count(v Value) int64 {
	if v.Kind != KindNumber {
		return 0
	}
	if n, ok := v.IntValue(); ok {
		return max(n, 0)
	}
	f, err := strconv.ParseFloat(v.Num, 64)
	if err != nil || math.IsNaN(f) || f <= 0 {
		return 0
	}
	if f >= math.MaxInt64 {
		return math.MaxInt64
	}
	return int64(f)
}

// positive is _nonnegative_int_or_zero: a positive int, else zero.
func positive(v Value) int64 {
	n, ok := v.IntValue()
	if !ok || n < 0 {
		return 0
	}
	return n
}

// strictCount is "type(value) is int and value >= 0".
func strictCount(v Value) (int64, bool) {
	n, ok := v.IntValue()
	return n, ok && n >= 0
}

func optionalCount(parent Value, key string) (int64, bool) {
	field, has := parent.Get(key)
	if !has {
		return 0, true
	}
	return strictCount(field)
}
