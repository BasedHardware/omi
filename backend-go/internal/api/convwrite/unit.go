// Package convwrite serves the live card and the retired Episodes polls that mark beta clients.
package convwrite

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Writer commits conversation edits and group changes.
type Writer interface {
	Feed(context.Context, apix.Call, Feed) (map[string]any, error)
	PrepareFeed(context.Context, apix.Call) (map[string]any, error)
	Mutate(context.Context, apix.Call, Mutation) (map[string]any, error)
	Edit(context.Context, apix.Call, Edit) (json.RawMessage, error)
	Unlink(context.Context, apix.Call, string) (map[string]any, error)
	Separate(context.Context, apix.Call, string) (map[string]any, error)
}

// Reader owns live markers and the guarded conversation projections.
type Reader interface {
	Search(context.Context, apix.Call, Search) (Page, error)
	Analytics(context.Context, apix.Call, string) (map[string]any, error)
	Recipients(context.Context, apix.Call, string) (map[string]any, error)
	Finalization(context.Context, apix.Call, string) (map[string]any, error)
	Wait(context.Context, apix.Call, string, string) (string, json.RawMessage, error)
	Live(context.Context, apix.Call, bool) (bool, map[string]any, error)
}

const channel = "X-Omi-App-Channel"

func beta(in apix.Input) (bool, *apix.Error) {
	return strings.EqualFold(strings.TrimSpace(in.Header(channel)), "beta"), nil
}

// Unit marks all polls as mutations because new clients change capture admission.
func Unit(r Reader, w Writer, a Admission) apix.Unit {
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
	u := apix.Unit{Name: "convwrite", Reasons: []apix.Reason{"live_unavailable", "episodes_unavailable", "conversation_edit", "summary_wait_off"}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/conversations/live", Policy: policy, Handle: live},
	}}
	u.Routes = append(u.Routes, homeRoutes(w, policy)...)
	policy.Headers = nil
	u.Routes = append(u.Routes, finishRoute(a, policy))
	for _, route := range []struct {
		method, name string
		get          func(context.Context, apix.Call, string) (map[string]any, error)
	}{
		{"GET", "finalization", r.Finalization},
		{"GET", "analytics", r.Analytics},
		{"GET", "share-recipients", r.Recipients},
		{"DELETE", "calendar-event", w.Unlink},
		{"POST", "capture-group/separate", w.Separate},
	} {
		status := apix.Typed(func(in apix.Input) (string, *apix.Error) { return in.Path("conversation_id"), nil }, func(ctx context.Context, c apix.Call, id string) (map[string]any, error) {
			out, err := route.get(ctx, c, id)
			if err != nil {
				return nil, editError(err)
			}
			return out, nil
		}, encode)
		u.Routes = append(u.Routes, apix.Route{Method: route.method, Pattern: "/v1/conversations/{conversation_id}/" + route.name, Policy: policy, Handle: status})
	}
	u.Routes = append(u.Routes, apix.Route{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/summary/wait", Policy: policy, Handle: wait(r)})
	for _, action := range []string{"starred", "visibility", "title", "summary", "events", taskItems, renameItem} {
		p := policy
		if action == "summary" || action == "events" || action == taskItems || action == renameItem {
			p.JSONBody, p.MaxBodyBytes = true, 1<<20
		}
		u.Routes = append(u.Routes, apix.Route{Method: "PATCH", Pattern: "/v1/conversations/{conversation_id}/" + action, Policy: p, Handle: edit(w, action)})
	}
	changes := policy
	changes.JSONBody, changes.MaxBodyBytes = true, 1<<20
	u.Routes = append(u.Routes, apix.Route{Method: "POST", Pattern: "/v1/conversations/{conversation_id}/mutations", Policy: changes, Handle: mutation(w)})
	u.Routes = append(u.Routes, apix.Route{Method: "DELETE", Pattern: "/v1/conversations/{conversation_id}/" + taskItems, Policy: changes, Handle: edit(w, removeItem)})
	changes.RateLimit = apix.RateLimit{Name: "conversations:search", Subject: apix.SubjectUID, Max: 60, Window: time.Hour, Outage: apix.OutageAllow}
	u.Routes = append(u.Routes, apix.Route{Method: "POST", Pattern: "/v1/conversations/search", Policy: changes, Handle: search(r)})
	policy.Headers = []string{channel, "X-App-Build"}
	add := func(method, pattern string, p apix.Policy) {
		u.Routes = append(u.Routes, apix.Route{Method: method, Pattern: pattern, Policy: p, Handle: episode(pattern)})
	}
	for _, pattern := range []string{"/v1/episodes", "/v1/episodes/live", "/v1/episodes/by-conversation/{conversation_id}", episodeDetail} {
		add("GET", pattern, policy)
	}
	write := policy
	write.RateLimit = apix.RateLimit{Name: "episodes:write", Subject: apix.SubjectUID, Max: 60, Window: time.Hour, Outage: apix.OutageAllow}
	add("POST", episodeDetail+"/items/{item_id}/dismiss", write)
	write.MaxBodyBytes, write.JSONBody = 1<<20, true
	add("POST", episodeDetail+"/wrap-up", write)
	policy.MaxBodyBytes, policy.JSONBody = 16<<20, true
	add("PATCH", episodeDetail+"/assign-speaker", policy)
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
