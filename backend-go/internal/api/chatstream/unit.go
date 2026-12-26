// Package chatstream defines unmounted mobile and desktop streaming turns.
package chatstream

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Gateway is the gatewayd boundary. Stream emits serially, stops on callback
// failure or cancellation and joins all producers before returning.
type Gateway interface {
	Stream(context.Context, apix.Call, Turn, func(Delta) error) (Completion, error)
}

// Tools authorizes each call for the owner and honors the per-call deadline.
type Tools interface {
	Execute(context.Context, apix.Call, ToolCall, DeviceDispatch) (string, error)
}

// Messages resolves owner-scoped sessions and commits mobile replies.
type Messages interface {
	StreamTarget(context.Context, apix.Call, string) (*string, error)
	SaveReply(context.Context, apix.Call, Reply) error
}

// Ports are supplied by the composition root.
type Ports struct {
	Gateway     Gateway
	Tools       Tools
	Messages    Messages
	Clock       clock.Clock
	ID          func() string
	ToolTimeout time.Duration
}

// Turn carries the original input and all completed mobile rounds.
type Turn struct {
	Text                 string
	AppID                *string
	SessionID            string
	FileIDs, DeviceTools []string
	PageContext          json.RawMessage
	TimeZone             string
	Desktop              *DesktopRequest
	Rounds               []Round
}

// DesktopRequest keeps structured content and client tool definitions intact.
type DesktopRequest struct {
	RequestID           string          `json:"-"`
	FrequencyPenalty    json.RawMessage `json:"frequency_penalty,omitempty"`
	LogitBias           json.RawMessage `json:"logit_bias,omitempty"`
	Logprobs            json.RawMessage `json:"logprobs,omitempty"`
	MaxCompletionTokens json.RawMessage `json:"max_completion_tokens,omitempty"`
	Metadata            json.RawMessage `json:"metadata,omitempty"`
	N                   json.RawMessage `json:"n,omitempty"`
	PresencePenalty     json.RawMessage `json:"presence_penalty,omitempty"`
	PromptCacheKey      json.RawMessage `json:"prompt_cache_key,omitempty"`
	PromptCacheOptions  json.RawMessage `json:"prompt_cache_options,omitempty"`
	ResponseFormat      json.RawMessage `json:"response_format,omitempty"`
	Seed                json.RawMessage `json:"seed,omitempty"`
	ServiceTier         json.RawMessage `json:"service_tier,omitempty"`
	Stop                json.RawMessage `json:"stop,omitempty"`
	StreamOptions       json.RawMessage `json:"stream_options,omitempty"`
	TopLogprobs         json.RawMessage `json:"top_logprobs,omitempty"`
	TopP                json.RawMessage `json:"top_p,omitempty"`
	User                json.RawMessage `json:"user,omitempty"`

	Model       string            `json:"model"`
	Messages    []json.RawMessage `json:"messages"`
	Tools       []json.RawMessage `json:"tools"`
	ToolChoice  json.RawMessage   `json:"tool_choice"`
	MaxTokens   int               `json:"max_tokens"`
	Temperature *float64          `json:"temperature"`
	Stream      bool              `json:"stream"`
}

// Round correlates each result with the assistant call at the same index.
type Round struct {
	Text    string
	Calls   []ToolCall
	Results []string
}

// ToolCall contains one complete gateway-assembled call.
type ToolCall struct {
	ID, Name  string
	Arguments json.RawMessage
}

// Delta carries one progress or visible text update.
type Delta struct {
	Text, Thought, AppID, Memory string
}

// Completion ends a gateway round. Desktop tool calls go back to the client.
type Completion struct {
	Calls        []ToolCall
	FinishReason string
	Usage        *Usage
}

// Usage counts prompt (including cache) and completion tokens.
type Usage struct{ Prompt, Completion int }

// Reply is the logical message, independent of its storage document ID.
type Reply struct {
	ID, Text, SessionID string
	FollowUp            string
	AppID               *string
	CreatedAt           time.Time
}

// Unit declares only streaming routes. No production binary mounts it.
func Unit(p Ports) (apix.Unit, error) {
	if p.Gateway == nil || p.Messages == nil || p.Tools == nil || p.Clock == nil || p.ID == nil || p.ToolTimeout <= 0 {
		return apix.Unit{}, errors.New("chatstream: incomplete ports or invalid tool timeout")
	}
	mobile := apix.Policy{
		Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, Timeout: apix.TimeoutStream, MaxBodyBytes: 1 << 20,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainChat,
		RateLimit: apix.RateLimit{Name: "chat:send_message", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow}}
	desktop := mobile
	desktop.MaxBodyBytes = 16 << 20
	desktop.Headers = []string{contractHeader, "X-Omi-Request-Id"}
	desktop.RateLimit = apix.RateLimit{Name: "desktop_chat", Subject: apix.SubjectUID, Max: 120, Window: time.Minute, Outage: apix.OutageRefuse}
	return apix.Unit{Name: "chatstream", Reasons: []apix.Reason{"chat_contract_unsupported", "chat_session_missing", "chat_history_gated", "chat_store_failed", "chat_generation_failed"}, Routes: []apix.Route{
		{Method: "POST", Pattern: "/v2/messages", Policy: mobile, Handle: apix.Typed(decodeMobile, p.prepare, output)},
		{Method: "POST", Pattern: "/v2/chat/completions", Policy: desktop, Handle: apix.Typed(decodeDesktop, p.prepare, output)},
	}}, nil
}

func output(o apix.Output) apix.Output { return o }

func decodeMobile(in apix.Input) (Turn, *apix.Error) {
	var body struct {
		Text    *string         `json:"text"`
		Files   []string        `json:"file_ids"`
		Devices []string        `json:"device_tools"`
		Page    json.RawMessage `json:"context"`
		Zone    string          `json:"time_zone"`
	}
	if json.Unmarshal(in.Body, &body) != nil || body.Text == nil {
		return Turn{}, apix.Invalid(apix.Issue{Type: "string_type", Loc: []any{"body", "text"}, Msg: "Input should be a valid string"})
	}
	app, _ := apix.QueryString(in, "app_id")
	if app == "" {
		app, _ = apix.QueryString(in, "plugin_id")
	}
	session, _ := apix.QueryString(in, "chat_session_id")
	return Turn{Text: *body.Text, AppID: optional(app), SessionID: session, FileIDs: body.Files, DeviceTools: body.Devices, PageContext: body.Page, TimeZone: body.Zone}, nil
}

func optional(s string) *string {
	if s == "" || s == "null" {
		return nil
	}
	return &s
}

const contractHeader = "X-Omi-Chat-Contract-Version"

func decodeDesktop(in apix.Input) (Turn, *apix.Error) {
	if versions := in.HeaderValues(contractHeader); len(versions) > 1 || (len(versions) == 1 && versions[0] != "1") {
		return Turn{}, &apix.Error{Status: 426, Reason: "chat_contract_unsupported", Detail: "Unsupported chat contract version"}
	}
	var d DesktopRequest
	// An omitted model leaves the pointer intact. An explicit null is invalid.
	body := struct {
		*DesktopRequest
		Model *string `json:"model"`
	}{&d, &d.Model}
	if json.Unmarshal(in.Body, &body) != nil || body.Model == nil || !d.Stream || len(d.Messages) == 0 {
		return Turn{}, apix.Invalid(apix.Issue{Type: "value_error", Loc: []any{"body"}, Msg: "Expected streaming completion with messages"})
	}
	if strings.TrimSpace(d.Model) == "" {
		d.Model = "omi:auto:chat-agent"
	}
	d.RequestID = in.Header("X-Omi-Request-Id")
	return Turn{Desktop: &d}, nil
}

func (p Ports) prepare(ctx context.Context, call apix.Call, t Turn) (apix.Output, error) {
	if t.SessionID != "" {
		app, err := p.Messages.StreamTarget(ctx, call, t.SessionID)
		if err != nil {
			return apix.Output{}, err
		}
		t.AppID = app
	}
	headers := map[string]string{"Content-Type": "text/event-stream; charset=utf-8"}
	if t.Desktop != nil {
		headers["Cache-Control"] = "no-cache"
		headers[contractHeader] = "1"
		if t.Desktop.RequestID == "" {
			t.Desktop.RequestID = p.ID()
		}
		headers["X-Request-Id"] = t.Desktop.RequestID
	}
	return apix.Output{Header: headers, StreamWithCall: func(ctx context.Context, live apix.Call, w apix.StreamWriter) error {
		s := &stream{check: ctx.Err, w: w}
		if t.Desktop != nil {
			return streamError(ctx, s, p.desktop(ctx, live, t, s))
		}
		return streamError(ctx, s, p.mobile(ctx, live, t, s))
	}}, nil
}

func streamError(ctx context.Context, s *stream, err error) error {
	if err == nil || ctx.Err() != nil || s.err != nil {
		return err
	}
	if _, ok := errors.AsType[*apix.Error](err); ok {
		return err
	}
	return &apix.Error{Status: 502, Reason: "chat_generation_failed", Detail: "Chat generation failed"}
}
