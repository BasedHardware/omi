// Package convwrite serves the live card and the retired Episodes polls that mark beta clients.
package convwrite

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Reader owns the marker writes and the bounded live lookup.
type Reader interface {
	Live(context.Context, apix.Call, bool) (bool, map[string]any, error)
	Episode(context.Context, apix.Call, string, string, string) error
}

const channel = "X-Omi-App-Channel"

func beta(in apix.Input) (bool, *apix.Error) {
	return strings.EqualFold(strings.TrimSpace(in.Header(channel)), "beta"), nil
}

// Unit marks all polls as mutations because new clients change capture admission.
func Unit(r Reader) apix.Unit {
	policy := apix.Policy{
		Effect: apix.EffectMutation, AuthActivity: apix.AuthWithActivityHooks, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
		Headers: []string{channel},
	}
	encode := func(body map[string]any) apix.Output { return apix.Output{Body: body} }
	live := apix.Typed(beta, func(ctx context.Context, c apix.Call, b bool) (map[string]any, error) {
		enabled, row, err := r.Live(ctx, c, b)
		if err != nil {
			return nil, err
		}
		if row != nil && !validCard(row) {
			return nil, &apix.Error{Status: 500, Reason: "live_unavailable", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
		}
		return map[string]any{"v3": enabled, "conversation": compact(row)}, nil
	}, encode)
	u := apix.Unit{Name: "convwrite", Reasons: []apix.Reason{"live_unavailable"}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/conversations/live", Policy: policy, Handle: live},
	}}
	policy.Headers = []string{channel, "X-App-Build"}
	for _, pattern := range []string{"/v1/episodes", "/v1/episodes/live", "/v1/episodes/by-conversation/{conversation_id}"} {
		u.Routes = append(u.Routes, apix.Route{Method: "GET", Pattern: pattern, Policy: policy, Handle: episode(r, pattern)})
	}
	return u
}

func compact(row map[string]any) map[string]any {
	if row == nil {
		return nil
	}
	out := map[string]any{}
	for _, k := range []string{"id", "status", "tile_state", "created_at", "started_at", "finished_at"} {
		v := row[k]
		if at, ok := v.(time.Time); ok {
			layout := time.RFC3339
			if at.Nanosecond()/1000 != 0 {
				layout = "2006-01-02T15:04:05.000000Z07:00"
			}
			v = at.UTC().Format(layout)
		}
		out[k] = v
	}
	out["structured"] = heading(row["structured"])
	if row["is_locked"] == true {
		out["is_locked"] = true
		return out
	}
	if ids, ok := row["v3_recording_ids"].([]any); ok {
		valid := []string{}
		for _, v := range ids[max(0, len(ids)-8):] {
			if id, ok := v.(string); ok && id != "" && !strings.Contains(id, "/") {
				valid = append(valid, id)
			}
		}
		out["v3_recording_ids"] = valid
	}
	if device, ok := row["v3_capture_device_id"].(string); ok && device != "" {
		out["v3_capture_device_id"] = device
	}
	return out
}

func heading(raw any) map[string]any {
	title := map[string]any{}
	if s, ok := raw.(map[string]any); ok {
		for _, key := range []string{"title", "emoji"} {
			if v, present := s[key]; present {
				title[key] = v
			}
		}
	}
	return title
}

func validCard(row map[string]any) bool {
	if raw, ok := row["created_at"].(string); ok {
		at, err := time.Parse(time.RFC3339, raw)
		if err != nil {
			return false
		}
		row["created_at"] = at
	}
	if _, ok := row["created_at"].(time.Time); !ok {
		return false
	}
	s, ok := row["structured"].(map[string]any)
	if !ok {
		return false
	}
	for _, key := range []string{"title", "emoji"} {
		if v, present := s[key]; present {
			if _, str := v.(string); !str {
				return false
			}
		}
	}
	return true
}
