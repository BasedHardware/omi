package rules

import (
	"encoding/json"
	"slices"
	"strconv"
	"strings"
)

// ChatRequest is a chat-completions request that passed validation.
type ChatRequest struct {
	// Model is the lane id, trimmed.
	Model string
	// Messages are the request's messages; an assistant message with no content has "".
	Messages []any
	// ResponseFormat is nil when the request named none.
	ResponseFormat map[string]any
	// Forwarded holds the parameters passed on to the provider, including tools,
	// tool_choice and stream when the request carried them.
	Forwarded map[string]any
}

const reasoningEffortMessage = "reasoning_effort must be one of ['high', 'low', 'max', 'medium', 'minimal', 'none', 'xhigh']"

func isReasoningEffort(v any) bool {
	switch v {
	case "none", "minimal", "low", "medium", "high", "xhigh", "max":
		return true
	}
	return false
}

// forwardedParam reports whether a top-level parameter is passed on to the provider.
func forwardedParam(name string) bool {
	switch name {
	case "frequency_penalty", "google", "logit_bias", "logprobs", "max_completion_tokens", "max_tokens", "n",
		"presence_penalty", "prompt_cache_options", "prompt_cache_key", "reasoning_effort", "seed",
		"service_tier", "stop", "stream_options", "temperature", "top_logprobs", "top_p", "user":
		return true
	}
	return false
}

// controlParam reports whether a top-level parameter is read by the gateway itself.
func controlParam(name string) bool {
	switch name {
	case "model", "messages", "response_format", "stream", "tools", "tool_choice", "metadata":
		return true
	}
	return false
}

// ValidateChat checks a chat-completions request against its lane, in the order the Python
// validator does, so the first problem reported is the same one.
func ValidateChat(body map[string]any, lane Lane) (ChatRequest, *Rejection) {
	model, ok := nonBlank(body["model"])
	if !ok {
		return ChatRequest{}, invalidRequest("model is required", "model")
	}
	if rejected := checkLaneFeatures(body, lane.Capabilities); rejected != nil {
		return ChatRequest{}, rejected
	}
	messages, rejected := validateMessages(body["messages"])
	if rejected != nil {
		return ChatRequest{}, rejected
	}
	format, rejected := validateResponseFormat(body["response_format"], lane.Capabilities.StructuredOutput)
	if rejected != nil {
		return ChatRequest{}, rejected
	}
	forwarded, rejected := validateForwarded(body, lane)
	if rejected != nil {
		return ChatRequest{}, rejected
	}
	return ChatRequest{Model: pyTrim(model), Messages: messages, ResponseFormat: format, Forwarded: forwarded}, nil
}

func checkLaneFeatures(body map[string]any, caps Capabilities) *Rejection {
	if body["stream"] == true && !caps.Streaming {
		return capabilityMismatch("streaming is not supported for this lane", "stream")
	}
	if _, present := body["tools"]; present && !caps.Tools {
		return capabilityMismatch("tools are not supported for this lane", "tools")
	}
	if choice, present := body["tool_choice"]; present && choice != nil && choice != "none" && !caps.Tools {
		return capabilityMismatch("tool_choice is not supported for this lane", "tool_choice")
	}
	return nil
}

func validateMessages(value any) ([]any, *Rejection) {
	messages, ok := value.([]any)
	if !ok || len(messages) == 0 {
		return nil, invalidRequest("messages must be a non-empty list", "messages")
	}
	validated := make([]any, 0, len(messages))
	for index, raw := range messages {
		param := "messages[" + strconv.Itoa(index) + "]"
		message, ok := asObject(raw)
		if !ok {
			return nil, invalidRequest("each message must be an object", param)
		}
		role, ok := message["role"].(string)
		if !ok || role == "" {
			return nil, invalidRequest("message role is required", param+".role")
		}
		if message["content"] == nil {
			if role != "assistant" {
				return nil, invalidRequest("message content is required", param+".content")
			}
			filled := make(map[string]any, len(message)+1)
			for key, item := range message {
				filled[key] = item
			}
			filled["content"] = ""
			message = filled
		}
		if rejected := validateContent(message["content"], param+".content"); rejected != nil {
			return nil, rejected
		}
		validated = append(validated, message)
	}
	return validated, nil
}

// validateContent accepts a string, or a non-empty list of text, image_url or file parts.
// Parts are checked in order: a malformed cache breakpoint on an earlier text part is
// reported before an unsupported later part.
func validateContent(content any, param string) *Rejection {
	unsupported := capabilityMismatch("only text, image_url, or file message content is supported for this lane", param)
	if _, ok := content.(string); ok {
		return nil
	}
	parts, ok := content.([]any)
	if !ok || len(parts) == 0 {
		return unsupported
	}
	for _, raw := range parts {
		part, ok := asObject(raw)
		if !ok {
			return unsupported
		}
		supported, rejected := supportedPart(part)
		if rejected != nil {
			return rejected
		}
		if !supported {
			return unsupported
		}
	}
	return nil
}

func supportedPart(part map[string]any) (bool, *Rejection) {
	switch part["type"] {
	case "text":
		if _, ok := part["text"].(string); !ok {
			return false, nil
		}
		if marker, present := part["prompt_cache_breakpoint"]; present && !isExplicitBreakpoint(marker) {
			return false, invalidRequest(`prompt_cache_breakpoint must be {"mode": "explicit"}`, "prompt_cache_breakpoint")
		}
		return true, nil
	case "image_url":
		image, _ := asObject(part["image_url"])
		_, ok := image["url"].(string)
		return ok, nil
	case "file":
		file, _ := asObject(part["file"])
		_, ok := file["file_id"].(string)
		return ok, nil
	}
	return false, nil
}

func isExplicitBreakpoint(v any) bool {
	marker, ok := asObject(v)
	return ok && len(marker) == 1 && marker["mode"] == "explicit"
}

func isExplicitCacheOptions(v any) bool {
	options, ok := asObject(v)
	return ok && len(options) == 2 && options["mode"] == "explicit" && options["ttl"] == "30m"
}

func validateResponseFormat(value any, supported StructuredOutput) (map[string]any, *Rejection) {
	if value == nil {
		return nil, nil
	}
	format, ok := asObject(value)
	if !ok {
		return nil, invalidRequest("response_format with json_schema is required", "response_format")
	}
	switch format["type"] {
	case string(JSONObject):
		if supported == StructuredNone {
			return nil, capabilityMismatch("lane does not support structured output", "response_format")
		}
		return format, nil
	case string(JSONSchema):
	default:
		return nil, capabilityMismatch("only json_schema structured output is supported for this lane", "response_format.type")
	}
	if supported != JSONSchema {
		return nil, capabilityMismatch("lane does not support json_schema structured output", "response_format")
	}
	schema, ok := asObject(format["json_schema"])
	if !ok {
		return nil, invalidRequest("response_format.json_schema must be an object", "response_format.json_schema")
	}
	if _, ok := nonBlank(schema["name"]); !ok {
		return nil, invalidRequest("response_format.json_schema.name is required", "response_format.json_schema.name")
	}
	if _, ok := asObject(schema["schema"]); !ok {
		return nil, invalidRequest("response_format.json_schema.schema must be an object", "response_format.json_schema.schema")
	}
	return format, nil
}

func validateForwarded(body map[string]any, lane Lane) (map[string]any, *Rejection) {
	var unknown []string
	forwarded := map[string]any{}
	for name, value := range body {
		switch {
		case forwardedParam(name):
			forwarded[name] = value
		case !controlParam(name):
			unknown = append(unknown, name)
		}
	}
	if len(unknown) > 0 {
		first := slices.Min(unknown)
		return nil, invalidRequest("unsupported chat completion parameter: "+first, first)
	}
	if rejected := validateOutputLimits(forwarded); rejected != nil {
		return nil, rejected
	}
	if options, present := forwarded["prompt_cache_options"]; present {
		if _, ok := asObject(options); !ok {
			return nil, invalidRequest("prompt_cache_options must be an object", "prompt_cache_options")
		}
		if !isExplicitCacheOptions(options) {
			return nil, invalidRequest(`prompt_cache_options must be {"mode": "explicit", "ttl": "30m"}`, "prompt_cache_options")
		}
	}
	if effort, present := forwarded["reasoning_effort"]; present && !isReasoningEffort(effort) {
		return nil, invalidRequest(reasoningEffortMessage, "reasoning_effort")
	}
	if tier, present := forwarded["service_tier"]; present {
		if tier != "flex" {
			return nil, invalidRequest("service_tier must be flex", "service_tier")
		}
		if !lane.Traits.ServiceTierFlex {
			return nil, capabilityMismatch("Flex processing is only enabled for scheduled background memory work", "service_tier")
		}
	}
	for _, name := range []string{"tools", "tool_choice", "stream"} {
		if value, present := body[name]; present {
			forwarded[name] = value
		}
	}
	return forwarded, nil
}

// positiveInt reports whether v is an integer literal above zero. The literal is compared
// as text, so a value larger than any machine integer is still recognised as positive.
func positiveInt(v any) bool {
	n, ok := v.(json.Number)
	return ok && isIntLiteral(n) && !strings.HasPrefix(string(n), "-") && strings.Trim(string(n), "0") != ""
}

func validateOutputLimits(forwarded map[string]any) *Rejection {
	for _, name := range []string{"max_tokens", "max_completion_tokens"} {
		if value := forwarded[name]; value != nil && !positiveInt(value) {
			return invalidRequest(name+" must be a positive integer", name)
		}
	}
	maxTokens, completion := forwarded["max_tokens"], forwarded["max_completion_tokens"]
	if maxTokens != nil && completion != nil && maxTokens != completion {
		return invalidRequest("max_tokens and max_completion_tokens must match when both are provided", "max_completion_tokens")
	}
	return nil
}
