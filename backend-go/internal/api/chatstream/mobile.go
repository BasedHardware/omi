package chatstream

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	maxRounds = 25
	failure   = "Unable to complete the response. Please try again."
	timeout   = "The response took too long. Please try again."
	delimiter = "<<<FOLLOWUP>>>"
)

type answer struct {
	strings.Builder
	pending     string
	tail        strings.Builder
	lineDone    bool
	hidden, nps bool
}

// Keep a possible split delimiter out of the mobile transcript.
func (a *answer) visible(text string) string {
	if a.hidden {
		a.capture(text)
		return ""
	}
	text = a.pending + text
	visible, tail, found := strings.Cut(text, delimiter)
	a.hidden = found
	a.pending = ""
	if found {
		a.capture(tail)
	} else {
		for i := min(len(text), len(delimiter)-1); i > 0; i-- {
			if strings.HasSuffix(text, delimiter[:i]) {
				a.pending = delimiter[:i]
				visible = text[:len(text)-i]
				break
			}
		}
	}
	_, _ = a.WriteString(visible)
	return visible
}

func (a *answer) emit(s *stream, d Delta) error {
	if d.Thought != "" {
		a.nps = a.nps || d.Thought != "Still working…"
		if d.AppID != "" {
			d.Thought += "|app_id:" + d.AppID
		}
		if err := s.frame("think", d.Thought); err != nil {
			return err
		}
	}
	if d.Memory == "updated" || d.Memory == "saved" {
		if err := s.frame("memory", d.Memory); err != nil {
			return err
		}
	}
	if text := a.visible(d.Text); text != "" {
		return s.frame("data", text)
	}
	return nil
}

func (p Ports) mobile(ctx context.Context, call apix.Call, t Turn, s *stream) error {
	if err := s.frame("think", "Preparing response…"); err != nil {
		return err
	}
	var a answer
	run, stop := context.WithTimeout(ctx, 150*time.Second)
	err := p.loop(run, call, t, s, &a)
	stop()
	if s.err != nil {
		return s.err
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if a.pending != "" {
		if writeErr := s.frame("data", a.pending); writeErr != nil {
			return writeErr
		}
		_, _ = a.WriteString(a.pending)
	}
	text := a.String()
	if a.hidden {
		text = strings.TrimRight(text, " \t\r\n")
	}
	if text == "" {
		text = failure
		if errors.Is(err, context.DeadlineExceeded) {
			text = timeout
		}
		if writeErr := s.frame("error", text); writeErr != nil {
			return writeErr
		}
	}
	reply := Reply{ID: p.ID(), Text: text, AppID: t.AppID, SessionID: t.SessionID, CreatedAt: p.Clock.Now().UTC().Truncate(time.Microsecond)}
	if err == nil && a.hidden {
		reply.FollowUp = a.question()
	}
	saveErr := p.Messages.SaveReply(ctx, call, reply)
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if saveErr != nil {
		// Python still completes the text client with a fresh in-memory ID.
		reply.ID = p.ID()
		reply.CreatedAt = p.Clock.Now().UTC().Truncate(time.Microsecond)
		a.nps = false
	}
	data, encodeErr := compact(message(reply, a.nps))
	if encodeErr != nil {
		return encodeErr
	}
	if writeErr := s.frame("done", base64.StdEncoding.EncodeToString(data)); writeErr != nil {
		return writeErr
	}
	if saveErr != nil {
		return saveErr
	}
	return err
}

func (p Ports) loop(ctx context.Context, call apix.Call, t Turn, s *stream, a *answer) error {
	seen := make(map[string]bool)
	for i := range maxRounds {
		if err := ctx.Err(); err != nil {
			return err
		}
		start := a.Len()
		end, err := p.Gateway.Stream(ctx, call, t, func(d Delta) error {
			if err := ctx.Err(); err != nil {
				return err
			}
			return a.emit(s, d)
		})
		if err != nil {
			return err
		}
		if s.err != nil {
			return s.err
		}
		if len(end.Calls) == 0 {
			return ctx.Err()
		}
		if i+1 == maxRounds || len(seen)+len(end.Calls) > maxRounds {
			return errors.New("chatstream: tool budget exhausted")
		}
		r := Round{Text: a.String()[start:], Calls: end.Calls}
		if err := p.execute(ctx, call, seen, &r, s, t.DeviceTools); err != nil {
			return err
		}
		t.Rounds = append(t.Rounds, r)
	}
	return errors.New("chatstream: round limit")
}

func (p Ports) execute(ctx context.Context, call apix.Call, seen map[string]bool, r *Round, s *stream, names []string) error {
	for _, c := range r.Calls {
		if c.ID == "" || c.Name == "" || seen[c.ID] || !json.Valid(c.Arguments) {
			return errors.New("chatstream: invalid tool call")
		}
		seen[c.ID] = true
	}
	for _, c := range r.Calls {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		r.Results = append(r.Results, p.tool(ctx, call, c, s.dispatch(names, c)))
		if s.err != nil {
			return s.err
		}
	}
	return ctx.Err()
}

func (p Ports) tool(ctx context.Context, call apix.Call, c ToolCall, dispatch DeviceDispatch) string {
	toolCtx, cancel := context.WithTimeout(ctx, p.ToolTimeout)
	defer cancel()
	result, err := p.Tools.Execute(toolCtx, call, c, dispatch)
	if toolCtx.Err() != nil || errors.Is(err, context.DeadlineExceeded) {
		return "Tool timed out."
	}
	if err != nil {
		return "Tool execution failed."
	}
	return result
}
