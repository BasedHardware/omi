package rules

import (
	"slices"
	"strconv"
	"unicode/utf8"
)

// Limits of the embeddings and decision-model surfaces (validator.py).
const (
	maxEmbeddingInputs     = 2048
	maxSystemOneStateChars = 96_000
	maxSystemOneQuestions  = 16
	maxSystemOneChoices    = 255
	minSystemOneScoreRungs = 2
	maxSystemOneScoreRungs = 10
)

// EmbeddingRequest is an embeddings request that passed validation.
type EmbeddingRequest struct {
	Model    string
	Inputs   []string
	TaskType string
	Title    string
}

// SystemOneRequest is a decision-model request that passed validation: one shared state
// and typed questions, no generated text.
type SystemOneRequest struct {
	Model string
	State string
	// Questions are the question names in request order.
	Questions []string
}

func firstUnknownKey(body map[string]any, allowed ...string) (string, bool) {
	var unknown []string
	for name := range body {
		if !slices.Contains(allowed, name) {
			unknown = append(unknown, name)
		}
	}
	if len(unknown) == 0 {
		return "", false
	}
	return slices.Min(unknown), true
}

// ValidateEmbedding checks an OpenAI-shaped embeddings request.
func ValidateEmbedding(body map[string]any) (EmbeddingRequest, *Rejection) {
	model, ok := nonBlank(body["model"])
	if !ok {
		return EmbeddingRequest{}, invalidRequest("model is required", "model")
	}
	inputs, rejected := embeddingInputs(body["input"])
	if rejected != nil {
		return EmbeddingRequest{}, rejected
	}
	if name, found := firstUnknownKey(body, "model", "input", "task_type", "title", "metadata"); found {
		return EmbeddingRequest{}, invalidRequest("unsupported embeddings parameter: "+name, name)
	}
	for _, field := range []string{"task_type", "title"} {
		if value := body[field]; value != nil {
			if _, ok := nonBlank(value); !ok {
				return EmbeddingRequest{}, invalidRequest(field+" must be a non-empty string", field)
			}
		}
	}
	return EmbeddingRequest{
		Model: pyTrim(model), Inputs: inputs,
		TaskType: trimmedOrEmpty(body["task_type"]), Title: trimmedOrEmpty(body["title"]),
	}, nil
}

func embeddingInputs(raw any) ([]string, *Rejection) {
	var inputs []string
	switch value := raw.(type) {
	case string:
		inputs = []string{value}
	case []any:
		for index, item := range value {
			text, ok := item.(string)
			if !ok || text == "" {
				return nil, invalidRequest("input items must be non-empty strings", "input["+strconv.Itoa(index)+"]")
			}
			inputs = append(inputs, text)
		}
	default:
		return nil, invalidRequest("input must be a string or a list of strings", "input")
	}
	if len(inputs) == 0 || len(inputs) > maxEmbeddingInputs {
		return nil, invalidRequest("input must contain between 1 and 2048 items", "input")
	}
	return inputs, nil
}

// ValidateSystemOne checks a decision-model request before it reaches the provider.
// questionOrder is the order of the keys of "questions" in the request: the first invalid
// question in that order is the one reported.
func ValidateSystemOne(body map[string]any, questionOrder []string) (SystemOneRequest, *Rejection) {
	model, ok := nonBlank(body["model"])
	if !ok {
		return SystemOneRequest{}, invalidRequest("model is required", "model")
	}
	if name, found := firstUnknownKey(body, "model", "state", "questions", "metadata"); found {
		return SystemOneRequest{}, invalidRequest("unsupported systemone parameter: "+name, name)
	}
	state, ok := nonBlank(body["state"])
	if !ok {
		return SystemOneRequest{}, invalidRequest("state must be a non-empty string", "state")
	}
	if utf8.RuneCountInString(state) > maxSystemOneStateChars {
		return SystemOneRequest{}, invalidRequest("state must be at most 96000 characters", "state")
	}
	questions, ok := asObject(body["questions"])
	if !ok || len(questions) == 0 {
		return SystemOneRequest{}, invalidRequest("questions must be a non-empty object", "questions")
	}
	if len(questions) > maxSystemOneQuestions {
		return SystemOneRequest{}, invalidRequest("questions must contain at most 16 entries", "questions")
	}
	names := orderedKeys(questions, questionOrder)
	for _, name := range names {
		if pyTrim(name) == "" {
			return SystemOneRequest{}, invalidRequest("question names must be non-empty strings", "questions")
		}
		param := "questions." + name
		question, ok := asObject(questions[name])
		if !ok {
			return SystemOneRequest{}, invalidRequest("each question must be an object", param)
		}
		if rejected := validateQuestion(question, param); rejected != nil {
			return SystemOneRequest{}, rejected
		}
	}
	return SystemOneRequest{Model: pyTrim(model), State: state, Questions: names}, nil
}

// orderedKeys returns the object's keys in the caller's order, followed by any key the
// caller did not list in sorted order, so every key is visited exactly once.
func orderedKeys(object map[string]any, order []string) []string {
	keys := make([]string, 0, len(object))
	for _, name := range order {
		if _, present := object[name]; present && !slices.Contains(keys, name) {
			keys = append(keys, name)
		}
	}
	var rest []string
	for name := range object {
		if !slices.Contains(keys, name) {
			rest = append(rest, name)
		}
	}
	slices.Sort(rest)
	return append(keys, rest...)
}

func validateQuestion(question map[string]any, param string) *Rejection {
	if name, found := firstUnknownKey(question, "type", "instructions", "criteria"); found {
		return invalidRequest("unsupported question field: "+name, param)
	}
	kind, _ := asString(question["type"])
	if kind != "noul" && kind != "choice" && kind != "score" {
		return invalidRequest("question type must be noul, choice, or score", param+".type")
	}
	if _, ok := nonBlank(question["instructions"]); !ok {
		return invalidRequest("question instructions are required", param+".instructions")
	}
	criteria := question["criteria"]
	switch kind {
	case "noul":
		if criteria != nil && !isStringMap(criteria, "true", "false") {
			return invalidRequest("noul criteria must map true/false to strings", param+".criteria")
		}
	case "choice":
		options, _ := asObject(criteria)
		if !isStringMap(criteria) || len(options) < 2 || len(options) > maxSystemOneChoices {
			return invalidRequest("choice criteria must map 2-255 options to strings", param+".criteria")
		}
	default:
		if !isScoreRungs(criteria) {
			return invalidRequest("score criteria must list 2-10 rungs", param+".criteria")
		}
	}
	return nil
}

func isScoreRungs(criteria any) bool {
	rungs, ok := criteria.([]any)
	if !ok || len(rungs) < minSystemOneScoreRungs || len(rungs) > maxSystemOneScoreRungs {
		return false
	}
	for _, rung := range rungs {
		if _, ok := nonBlank(rung); !ok {
			return false
		}
	}
	return true
}

// isStringMap reports whether v is an object of non-blank keys and non-blank string
// values, restricted to allowedKeys when any are given.
func isStringMap(v any, allowedKeys ...string) bool {
	items, ok := asObject(v)
	if !ok {
		return false
	}
	for key, text := range items {
		if len(allowedKeys) > 0 && !slices.Contains(allowedKeys, key) {
			return false
		}
		if _, ok := nonBlank(text); !ok || pyTrim(key) == "" {
			return false
		}
	}
	return true
}
