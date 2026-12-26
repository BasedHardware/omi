package chatextras

import (
	"context"
	"errors"
	"maps"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type chunk struct {
	ID      string         `json:"id"`
	Kind    string         `json:"object"`
	Created int64          `json:"created"`
	Model   string         `json:"model"`
	Choices []streamChoice `json:"choices"`
	Usage   *chatCounts    `json:"usage,omitempty"`
}

type streamChoice struct {
	Index  int    `json:"index"`
	Delta  object `json:"delta"`
	Finish any    `json:"finish_reason"`
}

type streamTool struct {
	Index    int              `json:"index"`
	ID       string           `json:"id,omitempty"`
	Type     string           `json:"type,omitempty"`
	Function streamedFunction `json:"function"`
}

type streamedFunction struct {
	Name      string `json:"name,omitempty"`
	Arguments string `json:"arguments"`
}

type directStream struct {
	frame       chunk
	writer      apix.StreamWriter
	message     directMessage
	nextTool    int
	toolIndexes map[int64]int
	partial     strings.Builder
}

func (s *directStream) send(delta object, reason any) error {
	s.frame.Choices = []streamChoice{{Delta: delta, Finish: reason}}
	if s.frame.Usage != nil {
		s.frame.Choices = []streamChoice{}
	}
	line, err := asciiValue(s.frame)
	if err != nil {
		return err
	}
	return sendChunk(s.writer, []byte("data: "+line+"\n\n"))
}

func (s *directStream) tool(block object, args string) error {
	t := streamTool{Index: s.nextTool, ID: stringOf(block["id"]), Type: "function", Function: streamedFunction{Name: stringOf(block["name"]), Arguments: args}}
	s.nextTool++
	return s.send(object{"tool_calls": []streamTool{t}}, nil)
}

func (s *directStream) delta(index int64, delta object) error {
	if index < 0 || index >= int64(len(s.message.Content)) {
		return errReply
	}
	switch delta["type"] {
	case "text_delta":
		text := stringOf(delta["text"])
		s.partial.WriteString(text)
		return s.send(object{"content": text}, nil)
	case "input_json_delta":
		args := stringOf(delta["partial_json"])
		s.partial.WriteString(args)
		if n, ok := s.toolIndexes[index]; ok {
			t := streamTool{Index: n, Function: streamedFunction{Arguments: args}}
			return s.send(object{"tool_calls": []streamTool{t}}, nil)
		}
	}
	return nil
}

func (s *directStream) finishBlock(index int64) error {
	if index < 0 || index >= int64(len(s.message.Content)) {
		return errReply
	}
	b := s.message.Content[index]
	switch b["type"] {
	case "text":
		b["text"] = stringOf(b["text"]) + s.partial.String()
	case "tool_use", "server_tool_use":
		var input any
		if s.partial.Len() > 0 && decode([]byte(s.partial.String()), &input, false) {
			b["input"] = input
		}
	}
	s.partial.Reset()
	return nil
}

func (s *directStream) receive(_ apix.Call, raw []byte) error {
	var event struct {
		Type    string        `json:"type"`
		Index   int64         `json:"index"`
		Message directMessage `json:"message"`
		Block   object        `json:"content_block"`
		Delta   object        `json:"delta"`
		Usage   object        `json:"usage"`
	}
	if !decode(raw, &event, false) {
		return errReply
	}
	switch event.Type {
	case "message_start":
		s.message = event.Message
	case "content_block_start":
		if event.Index != int64(len(s.message.Content)) || event.Block == nil {
			return errReply
		}
		s.message.Content = append(s.message.Content, event.Block)
		if event.Block["type"] == "tool_use" {
			s.toolIndexes[event.Index] = s.nextTool
			return s.tool(event.Block, "")
		}
	case "content_block_delta":
		return s.delta(event.Index, event.Delta)
	case "content_block_stop":
		return s.finishBlock(event.Index)
	case "message_delta":
		if s.message.Usage == nil {
			s.message.Usage = object{}
		}
		maps.Copy(s.message.Usage, event.Usage)
		s.message.Reason = stringOf(event.Delta["stop_reason"])
	case "error":
		return errReply
	}
	return nil
}

func (s *directStream) continued(content []object) error {
	for _, block := range content {
		switch block["type"] {
		case "text":
			if err := s.send(object{"content": block["text"]}, nil); err != nil {
				return err
			}
		case "tool_use":
			args, err := asciiValue(block["input"])
			if err != nil {
				return err
			}
			if err = s.tool(block, args); err != nil {
				return err
			}
		}
	}
	return nil
}

func (p ManagedChat) finishDirect(ctx context.Context, c apix.Call, r GatewayRequest, s *directStream) error {
	msg, usage, err := p.directMessages(ctx, c, r, &s.message)
	if err != nil && !errors.Is(err, errPauseLimit) {
		return err
	}
	if err == nil {
		if e := s.continued(msg.Content); e != nil {
			return e
		}
	}
	if e := p.Store.Tokens(ctx, c, usage); e != nil {
		return e
	}
	if err != nil {
		return err
	}
	if err = s.send(object{}, finishReason(msg.Reason)); err != nil {
		return err
	}
	counts := usage.counts()
	s.frame.Usage = &counts
	return s.send(nil, nil)
}

func (p ManagedChat) streamDirect(r GatewayRequest, execution string) func(context.Context, apix.Call, apix.StreamWriter) error {
	return func(ctx context.Context, c apix.Call, w apix.StreamWriter) error {
		id, err := p.NewID()
		if err != nil {
			return err
		}
		s := directStream{frame: chunk{ID: "chatcmpl-" + id, Kind: "chat.completion.chunk", Created: p.Clock.Now().Unix(), Model: stringOf(r.Body["model"])}, writer: w, toolIndexes: map[int64]int{}}
		if err = s.send(object{"role": "assistant"}, nil); err != nil {
			return err
		}
		r.Body["stream"] = true
		accepted := func(live apix.Call) error { return p.Store.Question(ctx, live, execution, r.Platform) }
		err = p.Gateway.Run(ctx, c, r, accepted, s.receive)
		if err == nil && s.message.Usage != nil {
			err = p.finishDirect(ctx, c, r, &s)
		} else if err == nil {
			err = errReply
		}
		if err != nil {
			if c.Err() != nil {
				return err
			}
			return upstreamFailure(w)
		}
		return sendChunk(w, []byte("data: [DONE]\n\n"))
	}
}
