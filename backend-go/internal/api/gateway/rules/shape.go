package rules

import "strconv"

// ChatShapeOK reports whether a provider's 200 body is a chat completion the gateway will
// pass on: an object with an id, a model, and at least one choice whose message is from the
// assistant. Anything else is a provider fault, not a result.
func ChatShapeOK(response Value) bool {
	object, _ := response.Get("object")
	id, _ := response.Get("id")
	model, _ := response.Get("model")
	choices, _ := response.Get("choices")
	if object.Kind != KindString || object.Str != "chat.completion" || id.Kind != KindString || id.Str == "" ||
		model.Kind != KindString || model.Str == "" || choices.Kind != KindArray || len(choices.Arr) == 0 {
		return false
	}
	for _, choice := range choices.Arr {
		message, _ := choice.Get("message")
		role, _ := message.Get("role")
		if role.Kind != KindString || role.Str != "assistant" {
			return false
		}
	}
	return true
}

// EmbeddingsShapeOK reports whether a provider's 200 body is an embeddings list: a non-empty
// "data" array whose every item carries an "embedding" array.
func EmbeddingsShapeOK(response Value) bool {
	object, _ := response.Get("object")
	data, _ := response.Get("data")
	if object.Kind != KindString || object.Str != "list" || data.Kind != KindArray || len(data.Arr) == 0 {
		return false
	}
	for _, item := range data.Arr {
		if embedding, _ := item.Get("embedding"); embedding.Kind != KindArray {
			return false
		}
	}
	return true
}

// EmbeddingInputs validates the "input" of an embeddings request: one string, or a list of
// one to 2048 non-empty strings. It returns the offending parameter name on refusal.
func EmbeddingInputs(input Value) ([]string, string, string) {
	const limit = 2048
	var inputs []string
	switch input.Kind {
	case KindString:
		inputs = []string{input.Str}
	case KindArray:
		for index, item := range input.Arr {
			if item.Kind != KindString || item.Str == "" {
				return nil, "input items must be non-empty strings", "input[" + strconv.Itoa(index) + "]"
			}
			inputs = append(inputs, item.Str)
		}
	case KindNull, KindBool, KindNumber, KindObject:
		return nil, "input must be a string or a list of strings", "input"
	default:
		return nil, "input must be a string or a list of strings", "input"
	}
	if len(inputs) == 0 || len(inputs) > limit {
		return nil, "input must contain between 1 and " + strconv.Itoa(limit) + " items", "input"
	}
	return inputs, "", ""
}

// PromptCacheKeyDocument is the text hashed into an owner-scoped prompt cache key:
// json.dumps([owner, key]) with Python's default separators.
func PromptCacheKeyDocument(owner, key string) []byte {
	left, leftErr := Encode(String(owner), Format{ASCII: true})
	right, rightErr := Encode(String(key), Format{ASCII: true})
	if leftErr != nil || rightErr != nil {
		return nil
	}
	out := append([]byte("["), left...)
	out = append(out, ", "...)
	out = append(out, right...)
	return append(out, ']')
}

// CacheOwnerScope names the owner a provider cache key is bound to: tenant and user
// together, so two tenants that reuse a uid can not share a cache entry. A request with no
// user has no scope and may not use a routing key at all.
func CacheOwnerScope(caller Caller) (string, bool) {
	if caller.UserUID == "" {
		return "", false
	}
	tenant := Null()
	if caller.HasTenant {
		tenant = String(caller.TenantID)
	}
	out, err := Encode(Value{Kind: KindArray, Arr: []Value{tenant, String(caller.UserUID)}}, Format{ASCII: true})
	return string(out), err == nil
}
