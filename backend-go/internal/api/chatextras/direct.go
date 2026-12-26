package chatextras

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ChatUsage separates billed tokens from the public completion counters.
type ChatUsage struct{ Input, Output, Cached, Written, Searches int64 }

type chatCounts struct {
	Prompt   int64            `json:"prompt_tokens"`
	Output   int64            `json:"completion_tokens"`
	Total    int64            `json:"total_tokens"`
	Details  map[string]int64 `json:"prompt_tokens_details,omitempty"`
	Searches int64            `json:"web_search_requests,omitempty"`
}

func (u *ChatUsage) counts() chatCounts {
	prompt := u.Input + u.Cached + u.Written
	result := chatCounts{Prompt: prompt, Output: u.Output, Total: prompt + u.Output, Searches: u.Searches}
	if u.Cached != 0 {
		result.Details = map[string]int64{"cached_tokens": u.Cached}
	}
	return result
}

func (u *ChatUsage) merge(raw object) {
	n := func(v any) int64 {
		count, err := tokenCount(v)
		if err != nil {
			return 0
		}
		return count
	}
	u.Input += n(raw["input_tokens"])
	u.Output += n(raw["output_tokens"])
	u.Cached += n(raw["cache_read_input_tokens"])
	u.Written += n(raw["cache_creation_input_tokens"])
	searches := n(raw["web_search_requests"])
	if searches == 0 {
		searches = n(asObject(raw["server_tool_use"])["web_search_requests"])
	}
	u.Searches += searches
}

func finishReason(reason string) string {
	switch reason {
	case "max_tokens":
		return "length"
	case "tool_use":
		return "tool_calls"
	default:
		return "stop"
	}
}

type directMessage struct {
	ID      string   `json:"id"`
	Content []object `json:"content"`
	Usage   object   `json:"usage"`
	Reason  string   `json:"stop_reason"`
}

var errPauseLimit = errors.New("pause continuation limit")

func (p ManagedChat) directMessages(ctx context.Context, c apix.Call, r GatewayRequest, first *directMessage) (directMessage, ChatUsage, error) {
	var msg directMessage
	var usage ChatUsage
	var content []object
	if first != nil {
		msg = *first
		usage.merge(msg.Usage)
	}
	for i := 0; i <= 3; i++ {
		if i > 0 {
			r.Streaming = false
			r.Body["stream"] = false
			turns, ok := r.Body["messages"].([]object)
			if !ok {
				return msg, usage, errReply
			}
			r.Body["messages"] = append(turns, object{"role": "assistant", "content": msg.Content})
		}
		if i > 0 || first == nil {
			msg = directMessage{}
			if err := p.Gateway.Run(ctx, c, r, nil, msg.receive); err != nil {
				return msg, usage, err
			}
			content = append(content, msg.Content...)
			usage.merge(msg.Usage)
		}
		if msg.Reason != "pause_turn" {
			msg.Content = content
			return msg, usage, nil
		}
	}
	return msg, usage, errPauseLimit
}

// Desktop parses the argument string and SSE lines as compact ASCII JSON.
func asciiValue(v any) (string, error) {
	var raw bytes.Buffer
	enc := json.NewEncoder(&raw)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return "", err
	}
	var b strings.Builder
	for _, r := range strings.TrimSuffix(raw.String(), "\n") {
		switch {
		case r < 127:
			b.WriteRune(r)
		case r <= 0xffff:
			fmt.Fprintf(&b, "\\u%04x", r)
		default:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&b, "\\u%04x\\u%04x", hi, lo)
		}
	}
	return b.String(), nil
}

func (m *directMessage) assistant() (object, error) {
	var tools []object
	var text strings.Builder
	for _, b := range m.Content {
		switch b["type"] {
		case "text":
			text.WriteString(stringOf(b["text"]))
		case "tool_use":
			args, err := asciiValue(b["input"])
			if err != nil {
				return nil, err
			}
			tools = append(tools, object{"id": b["id"], "type": "function", "function": object{"name": b["name"], "arguments": args}})
		}
	}
	out := object{"role": "assistant", "content": nil}
	if text.Len() > 0 {
		out["content"] = text.String()
	}
	if len(tools) > 0 {
		out["tool_calls"] = tools
	}
	return out, nil
}

func (p ManagedChat) directReply(ctx context.Context, c apix.Call, r GatewayRequest, execution string, headers map[string]string) (apix.Output, error) {
	msg, usage, err := p.directMessages(ctx, c, r, nil)
	if err != nil {
		if errors.Is(err, errPauseLimit) {
			if e := p.Store.Tokens(ctx, c, usage); e != nil {
				return unavailable()
			}
		}
		return detail(502, "Upstream provider error"), nil
	}
	if err = p.Store.Question(ctx, c, execution, r.Platform); err != nil {
		return unavailable()
	}
	if err = p.Store.Tokens(ctx, c, usage); err != nil {
		return unavailable()
	}
	assistant, err := msg.assistant()
	if err != nil {
		return unavailable()
	}
	choice := object{"index": 0, "message": assistant, "finish_reason": finishReason(msg.Reason)}
	body := object{"id": "chatcmpl-" + msg.ID, "object": "chat.completion", "created": p.Clock.Now().Unix(), "model": r.Body["model"], "choices": []object{choice}, "usage": usage.counts()}
	return apix.Output{Header: headers, Body: body}, nil
}

// Arguments are exposed as a JSON string. Retain the provider's key order.
func (m *directMessage) receive(_ apix.Call, raw []byte) error {
	if !decode(raw, m, false) {
		return errReply
	}
	for _, block := range m.Content {
		if block["type"] != "tool_use" {
			continue
		}
		var original struct {
			Content []struct {
				Input json.RawMessage `json:"input"`
			} `json:"content"`
		}
		if !decode(raw, &original, false) || len(original.Content) != len(m.Content) {
			return errReply
		}
		for i, b := range m.Content {
			if b["type"] == "tool_use" && original.Content[i].Input != nil {
				b["input"] = original.Content[i].Input
			}
		}
		break
	}
	return nil
}
