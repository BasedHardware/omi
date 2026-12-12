package chatwrite

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const jsonLimit = 1 << 20

// Unit returns declarations only. No production server mounts these routes.
func Unit(p Ports) apix.Unit {
	routes := []apix.Route{
		route("POST", "/v2/messages/device-tool/{call_id}/result", jsonLimit, "chat:device_tool_result", 600, p.submit),
		route("POST", "/v2/messages/share", jsonLimit, "", 0, p.share),
		route("PATCH", "/v2/messages/{message_id}/rating", jsonLimit, "", 0, p.rate, "X-App-Platform", "X-App-Version", "X-App-Build"),
		route("POST", "/v2/voice-message/transcribe", 201<<20, "voice:transcribe", 60, p.transcribe, "Content-Type", "X-App-Platform"),
		route("POST", "/v2/chat-sessions", jsonLimit, "", 0, p.session(true)),
		route("PATCH", "/v2/chat-sessions/{session_id}", jsonLimit, "", 0, p.session(false)),
		route("DELETE", "/v2/chat-sessions/{session_id}", apix.BodyNone, "", 0, p.drop),
	}
	for _, v := range []string{"/v1", "/v2"} {
		routes = append(routes,
			route("POST", v+"/messages/{message_id}/report", apix.BodyNone, "", 0, p.report),
			route("POST", v+"/initial-message", apix.BodyNone, "chat:initial", 60, p.initial(false, false)),
			route("DELETE", v+"/messages", apix.BodyNone, "", 0, p.initial(true, v == "/v2")),
			route("POST", v+"/files", 201<<20, "file:upload", 40, p.upload(v == "/v2"), "Content-Type"))
	}
	return apix.Unit{Name: "gp-chat-write", Reasons: Reasons(), Routes: routes}
}

func route(method, path string, maxBytes int64, name string, maxRequests int, h apix.HandlerFunc, headers ...string) apix.Route {
	rate := apix.NoRateLimit()
	if name != "" {
		rate = apix.RateLimit{Name: name, Subject: apix.SubjectUID, Max: maxRequests, Window: time.Hour, Outage: apix.OutageAllow}
	}
	policy := apix.FirstPartyReadPolicy(apix.DomainChat, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, rate)
	if name == "chat:device_tool_result" {
		policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
		policy.RateLimit.Outage = apix.OutageRefuse
	}
	policy.MaxBodyBytes = maxBytes
	policy.Headers = headers
	policy.Effect = apix.EffectMutation
	return apix.Route{Method: method, Pattern: path, Policy: policy, Handle: h}
}

func decode(in apix.Input) (map[string]json.RawMessage, error) {
	var body map[string]json.RawMessage
	if len(in.Body) == 0 {
		return nil, invalid("missing")
	}
	if err := json.Unmarshal(in.Body, &body); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return nil, apix.BadJSON(syntax.Offset - 1)
		}
		return nil, invalid("model_attributes_type")
	}
	if body == nil {
		return nil, invalid("missing")
	}
	return body, nil
}

func optional[T any](body map[string]json.RawMessage, key, kind string) (*T, error) {
	var v *T
	if raw, ok := body[key]; ok && json.Unmarshal(raw, &v) != nil {
		return nil, invalid(kind, key)
	}
	return v, nil
}

func query(in apix.Input, key string) string {
	v := in.Query(key)
	if len(v) == 0 {
		return ""
	}
	return v[len(v)-1]
}

func (p Ports) report(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	detail, err := p.Messages.Report(ctx, c, in.Path("message_id"))
	if err != nil {
		return apix.Output{}, err
	}
	if detail == "Message not found" {
		return fail(404, detail)
	}
	if detail != "" {
		return fail(400, detail)
	}
	return apix.Output{Body: Fields{"message": "Message reported"}}, nil
}

func (p Ports) submit(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	body, err := decode(in)
	if err != nil {
		return apix.Output{}, err
	}
	raw, ok := body["result"]
	if !ok {
		return apix.Output{}, invalid("missing", "result")
	}
	if len(raw) == 0 || raw[0] != '{' {
		return apix.Output{}, invalid("dict_type", "result")
	}
	id := in.Path("call_id")
	if id == "" || utf8.RuneCountInString(id) > 100 || strings.Contains(id, ":") {
		return fail(400, "Invalid call_id")
	}
	encoded, err := deviceJSON(raw)
	if err != nil {
		return apix.Output{}, err
	}
	if len(encoded) > 65536 {
		return fail(413, "Device tool result too large")
	}
	accepted, err := p.Delivery.Submit(ctx, c, id, encoded)
	if err != nil {
		return apix.Output{}, err
	}
	if !accepted {
		return fail(404, "No such in-flight device tool call")
	}
	return apix.Output{Body: Fields{"status": "accepted"}}, nil
}

func (p Ports) share(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	body, err := decode(in)
	if err != nil {
		return apix.Output{}, err
	}
	raw, ok := body["message_ids"]
	if !ok {
		return fail(400, "No message IDs provided")
	}
	var list []json.RawMessage
	if json.Unmarshal(raw, &list) != nil || list == nil {
		return apix.Output{}, invalid("list_type", "message_ids")
	}
	if len(list) == 0 {
		return fail(400, "No message IDs provided")
	}
	ids := make([]string, len(list))
	for i, v := range list {
		if v[0] != '"' || json.Unmarshal(v, &ids[i]) != nil {
			return apix.Output{}, invalid("string_type", "message_ids", i)
		}
	}
	index, err := p.Messages.Missing(ctx, c, ids)
	if err != nil {
		return apix.Output{}, err
	}
	if index >= 0 {
		return fail(404, fmt.Sprintf("Message %s not found", ids[index]))
	}
	token, err := p.Delivery.Share(ctx, c, ids)
	if err != nil || token == "" {
		return fail(500, "Failed to create share link")
	}
	base := strings.TrimRight(p.ShareBase, "/")
	if base == "" {
		base = "https://h.omi.me"
	}
	return apix.Output{Body: Fields{"token": token, "url": base + "/chat/" + token}}, nil
}
