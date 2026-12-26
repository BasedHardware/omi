package chatextras

import (
	"context"
	"errors"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (r proxyCall) failure(status int, code, message string) apix.Output {
	retry := false
	after := ""
	upstream := status
	switch {
	case code == "provider_timeout":
		status = 504
	case status == 429:
		retry = true
		after = "30"
	case status >= 500:
		status = 503
		retry = true
		after = "1"
	}
	h := r.headers("llm_gateway")
	h["X-Omi-Upstream-Status"] = strconv.Itoa(upstream)
	if after != "" {
		h["Retry-After"] = after
	}
	return r.errorResponse(status, code, message, retry, h)
}

func (r proxyCall) errorResponse(status int, code, message string, retry bool, h map[string]string) apix.Output {
	h["X-Omi-Retryable"] = strconv.FormatBool(retry)
	h["X-Omi-Error-Class"] = code
	h["X-Omi-Failure-Phase"] = "gateway"
	return apix.Output{Status: status, Header: h, Reason: reasonDependency, Body: object{"error": code, "message": message, "request_id": r.ID, "retryable": retry}}
}

func providerFailure(status int, raw []byte) (code, message string) {
	var body object
	if decode(raw, &body, false) {
		failure := asObject(body["error"])
		message = stringOf(failure["message"])
		if status >= 500 && failure["failure_class"] == "timeout_before_output" {
			code = "provider_timeout"
		}
	}
	if message == "" {
		message = "gateway request failed"
	}
	switch {
	case code != "":
		return code, message
	case status == 429:
		return "provider_rate_limited", message
	case status >= 500:
		return "provider_unavailable", message
	default:
		return "provider_rejected", message
	}
}

func (p Gemini) run(ctx context.Context, c apix.Call, r proxyCall) (object, apix.Output) {
	status, raw, err := p.Provider.Proxy(ctx, c, r.ProxyRequest, nil)
	if err != nil {
		if errors.Is(err, context.DeadlineExceeded) {
			return nil, r.errorResponse(504, "provider_deadline_exceeded", "Gemini gateway request exceeded the Omi logical deadline", false, r.headers("llm_gateway"))
		}
		return nil, r.errorResponse(502, "provider_transport_error", "Gemini gateway transport failed", false, r.headers("llm_gateway"))
	}
	if status >= 400 {
		code, message := providerFailure(status, raw)
		return nil, r.failure(status, code, message)
	}
	var out object
	if !decode(raw, &out, false) || out == nil {
		return nil, apix.Output{Status: 500, Reason: reasonDependency, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	return out, apix.Output{}
}

type gemFunction struct {
	Name any    `json:"name"`
	Args object `json:"args"`
}
type gemPart struct {
	Text      *string      `json:"text,omitempty"`
	Function  *gemFunction `json:"functionCall,omitempty"`
	Signature string       `json:"thoughtSignature,omitempty"`
}

func signatureOf(call object) string {
	return stringOf(asObject(asObject(call["extra_content"])["google"])["thought_signature"])
}
func functionPart(name any, args, sig string) gemPart {
	var values object
	if !decode([]byte(args), &values, false) || values == nil {
		values = object{}
	}
	return gemPart{Function: &gemFunction{name, values}, Signature: sig}
}

func firstChoice(o object) object {
	if choices := list(o["choices"]); len(choices) > 0 {
		return asObject(choices[0])
	}
	return nil
}

func (r proxyCall) result(parts []gemPart, reason string, terminal bool) object {
	candidate := object{}
	if terminal {
		end := "STOP"
		switch reason {
		case "length":
			end = "MAX_TOKENS"
		case "content_filter":
			end = "SAFETY"
		}
		candidate["finishReason"] = end
		if len(parts) == 0 {
			parts = []gemPart{{Text: new(string)}}
		}
	}
	candidate["content"] = object{"parts": parts}
	return object{"candidates": []object{candidate}, "modelVersion": r.model}
}

func (r proxyCall) completion(out object) object {
	choice := firstChoice(out)
	msg := asObject(choice["message"])
	var parts []gemPart
	if text := stringOf(msg["content"]); text != "" {
		parts = append(parts, gemPart{Text: &text})
	}
	for _, raw := range list(msg["tool_calls"]) {
		call := asObject(raw)
		if f := asObject(call["function"]); f != nil {
			parts = append(parts, functionPart(f["name"], stringOf(f["arguments"]), signatureOf(call)))
		}
	}
	response := r.result(parts, stringOf(choice["finish_reason"]), true)
	if usage := asObject(out["usage"]); usage != nil {
		meta := object{}
		for from, to := range map[string]string{"prompt_tokens": "promptTokenCount", "completion_tokens": "candidatesTokenCount", "total_tokens": "totalTokenCount"} {
			v, ok := usage[from]
			if !ok {
				v = 0
			}
			meta[to] = v
		}
		response["usageMetadata"] = meta
	}
	return response
}

type toolFragments struct {
	name, sig string
	args      strings.Builder
}

type gemStream struct {
	request  proxyCall
	pending  map[int64]*toolFragments
	order    []int64
	terminal bool
	bytes    int
	writer   apix.StreamWriter
}

func (s *gemStream) fragment(call object) {
	index, e := tokenCount(call["index"])
	if e != nil {
		index = 0
	}
	item := s.pending[index]
	if item == nil {
		item = &toolFragments{}
		s.pending[index] = item
		s.order = append(s.order, index)
	}
	if sig := signatureOf(call); sig != "" {
		item.sig = sig
	}
	f := asObject(call["function"])
	if name := stringOf(f["name"]); name != "" {
		item.name = name
	}
	item.args.WriteString(stringOf(f["arguments"]))
}

func (s *gemStream) receive(raw []byte) error {
	s.bytes += len(raw)
	if s.bytes > 16<<20 {
		return errReply
	}
	var out object
	if !decode(raw, &out, false) {
		return nil
	}
	choice := firstChoice(out)
	delta := asObject(choice["delta"])
	var parts []gemPart
	if text := stringOf(delta["content"]); text != "" {
		parts = append(parts, gemPart{Text: &text})
	}
	for _, v := range list(delta["tool_calls"]) {
		if call := asObject(v); call != nil {
			s.fragment(call)
		}
	}
	reason := stringOf(choice["finish_reason"])
	if reason != "" {
		s.terminal = true
		for _, index := range s.order {
			item := s.pending[index]
			parts = append(parts, functionPart(item.name, item.args.String(), item.sig))
		}
		clear(s.pending)
		s.order = nil
	} else if len(parts) == 0 {
		return nil
	}
	event, err := asciiValue(s.request.result(parts, reason, reason != ""))
	if err != nil {
		return err
	}
	return sendChunk(s.writer, []byte("data: "+event+"\n\n"))
}

func (p Gemini) geminiStream(r proxyCall) func(context.Context, apix.Call, apix.StreamWriter) error {
	return func(ctx context.Context, c apix.Call, w apix.StreamWriter) error {
		s := gemStream{request: r, pending: map[int64]*toolFragments{}, writer: w}
		status, raw, err := p.Provider.Proxy(ctx, c, r.ProxyRequest, s.receive)
		code := "incomplete_stream"
		switch {
		case c.Err() != nil:
			return c.Err()
		case errors.Is(err, context.DeadlineExceeded):
			code = "provider_timeout"
		case err != nil:
			code = "provider_transport_error"
		case status >= 400:
			code, _ = providerFailure(status, raw)
		case s.terminal:
			return nil
		}
		return sendChunk(w, []byte(`data: {"error":"`+code+`","phase":"gateway","request_id":"`+r.ID+`","retryable":false}`+"\n\n"))
	}
}
