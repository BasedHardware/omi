package chatstream

import (
	"context"
	"fmt"
	"strings"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type chunk struct {
	ID      string      `json:"id"`
	Object  string      `json:"object"`
	Created int64       `json:"created"`
	Model   string      `json:"model"`
	Choices []choice    `json:"choices"`
	Usage   *tokenUsage `json:"usage,omitempty"`
}
type choice struct {
	Index  int          `json:"index"`
	Delta  desktopDelta `json:"delta"`
	Finish *string      `json:"finish_reason"`
}
type desktopDelta struct {
	Role    string       `json:"role,omitempty"`
	Content string       `json:"content,omitempty"`
	Tools   []clientCall `json:"tool_calls,omitempty"`
}
type clientCall struct {
	Index    int      `json:"index"`
	ID       string   `json:"id"`
	Type     string   `json:"type"`
	Function function `json:"function"`
}
type function struct {
	Name      string `json:"name"`
	Arguments string `json:"arguments"`
}
type tokenUsage struct {
	Prompt     int `json:"prompt_tokens"`
	Completion int `json:"completion_tokens"`
	Total      int `json:"total_tokens"`
}

// Desktop uses json.dumps with ensure_ascii=True, including surrogate pairs.
func ascii(data []byte) string {
	var b strings.Builder
	for _, r := range string(data) {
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
	return b.String()
}

func (c chunk) send(s *stream, d desktopDelta, finish *string) error {
	c.Choices = []choice{{Delta: d, Finish: finish}}
	if c.Usage != nil {
		c.Choices = []choice{}
	}
	data, err := compact(c)
	if err != nil {
		return err
	}
	return s.frame("data", ascii(data))
}

func (p Ports) desktop(ctx context.Context, call apix.Call, t Turn, s *stream) error {
	c := chunk{ID: "chatcmpl-" + p.ID(), Object: "chat.completion.chunk", Created: p.Clock.Now().Unix(), Model: t.Desktop.Model}
	if err := c.send(s, desktopDelta{Role: "assistant"}, nil); err != nil {
		return err
	}
	end, err := p.Gateway.Stream(ctx, call, t, func(d Delta) error {
		if d.Text == "" {
			return nil
		}
		return c.send(s, desktopDelta{Content: d.Text}, nil)
	})
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if err != nil {
		if writeErr := s.frame("data", `{"error":{"message":"Upstream provider error","type":"server_error","code":502}}`); writeErr != nil {
			return writeErr
		}
	} else if sendErr := c.finish(s, end); sendErr != nil {
		return sendErr
	}
	if writeErr := s.frame("data", "[DONE]"); writeErr != nil {
		return writeErr
	}
	return err
}

func (c chunk) finish(s *stream, end Completion) error {
	reason := end.FinishReason
	if reason == "" {
		reason = "stop"
	}
	for i, tc := range end.Calls {
		reason = "tool_calls"
		tool := clientCall{Index: i, ID: tc.ID, Type: "function", Function: function{Name: tc.Name, Arguments: string(tc.Arguments)}}
		if err := c.send(s, desktopDelta{Tools: []clientCall{tool}}, nil); err != nil {
			return err
		}
	}
	if err := c.send(s, desktopDelta{}, &reason); err != nil {
		return err
	}
	if u := end.Usage; u != nil {
		c.Usage = &tokenUsage{Prompt: u.Prompt, Completion: u.Completion, Total: u.Prompt + u.Completion}
		return c.send(s, desktopDelta{}, nil)
	}
	return nil
}
