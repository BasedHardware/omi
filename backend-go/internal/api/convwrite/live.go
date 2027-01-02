package convwrite

import (
	"context"
	"encoding/json"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Reader returns the most recent active window for the authenticated owner.
type Reader interface {
	Recipients(context.Context, apix.Call, Edit) (map[string]any, error)
	Analytics(context.Context, apix.Call, Edit) (map[string]any, error)
	Edit(context.Context, apix.Call, Edit) (json.RawMessage, error)
	Live(context.Context, apix.Call, bool, bool) (bool, map[string]any, error)
}

const channel = "X-Omi-App-Channel"

func beta(in apix.Input) (bool, *apix.Error) {
	return strings.EqualFold(strings.TrimSpace(in.Header(channel)), "beta"), nil
}

// Actions registers the read-only preview and full-mode actions. Live refreshes admission on GET.
func Actions(r Reader) apix.Unit {
	policy := apix.Policy{
		Effect: apix.EffectMutation, AuthActivity: apix.AuthWithActivityHooks, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
		Headers: []string{channel},
	}
	encode := func(body map[string]any) apix.Output { return apix.Output{Body: body} }
	live := func(refresh bool) apix.HandlerFunc {
		decode := beta
		if !refresh {
			decode = func(apix.Input) (bool, *apix.Error) { return false, nil }
		}
		return apix.Typed(decode, func(ctx context.Context, c apix.Call, b bool) (map[string]any, error) {
			enabled, row, err := r.Live(ctx, c, b, refresh)
			if err != nil {
				return nil, err
			}
			if row != nil && !validCard(row) {
				return nil, &apix.Error{Status: 500, Reason: "live_unavailable", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
			}
			return map[string]any{"v3": enabled, "conversation": compact(row)}, nil
		}, encode)
	}
	preview := policy
	preview.Effect, preview.AuthActivity, preview.Headers = apix.EffectPureRead, apix.AuthReadOnly, nil
	u := apix.Unit{Name: "convwrite", Reasons: []apix.Reason{"live_unavailable", "conversation_edit"}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/conversations/live", Policy: policy, Handle: live(true)},
		{Method: "GET", Pattern: "/v1/conversations/live/preview", Policy: preview, Handle: live(false)},
	}}
	policy.Headers = []string{"X-App-Platform", "X-App-Version"}
	for _, action := range []string{"starred", "title", "visibility", "calendar-event"} {
		method := "PATCH"
		if action == "calendar-event" {
			method = "DELETE"
		}
		u.Routes = append(u.Routes, apix.Route{Method: method, Pattern: base + "/" + action, Policy: policy, Handle: edit(r, action)})
	}
	policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	for _, action := range []string{"analytics", "share-recipients"} {
		read := apix.Typed(func(in apix.Input) (Edit, *apix.Error) { return decodeEdit(in, action) }, func(ctx context.Context, c apix.Call, e Edit) (map[string]any, error) {
			var result map[string]any
			var err error
			if action == "analytics" {
				result, err = r.Analytics(ctx, c, e)
			} else {
				result, err = r.Recipients(ctx, c, e)
			}
			if err != nil {
				return nil, editError(err)
			}
			return result, nil
		}, encode)
		u.Routes = append(u.Routes, apix.Route{Method: "GET", Pattern: base + "/" + action, Policy: policy, Handle: read})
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
			v = at.Format(layout)
		}
		out[k] = v
	}
	title := heading(row["structured"])
	out["structured"] = title
	if row["is_locked"] == true {
		out["is_locked"] = true
		return out
	}
	if gist, ok := row["early_overview"].(string); ok && gist != "" {
		title["overview"] = gist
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
	for _, key := range []string{"created_at", "started_at", "finished_at"} {
		value, ok := liveTime(row[key])
		if !ok {
			return false
		}
		row[key] = value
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

// FastAPI accepts ISO strings and Unix seconds or milliseconds in a datetime field.
func liveTime(v any) (any, bool) {
	var seconds float64
	switch x := v.(type) {
	case time.Time:
		return x, true
	case int64:
		seconds = float64(x)
	case float64:
		seconds = x
	case string:
		for _, layout := range []string{time.RFC3339, "2006-01-02T15:04:05", "2006-01-02"} {
			if t, err := time.Parse(layout, x); err == nil {
				if layout == time.RFC3339 {
					return t, true
				}
				if t.Nanosecond()/1000 != 0 {
					return t.Format("2006-01-02T15:04:05.000000"), true
				}
				return t.Format("2006-01-02T15:04:05"), true
			}
		}
		n, err := strconv.ParseFloat(x, 64)
		if err != nil {
			return nil, false
		}
		seconds = n
	default:
		return nil, false
	}
	if math.Abs(seconds) > 2e10 {
		seconds /= 1000
	}
	whole, frac := math.Modf(seconds)
	t := time.Unix(int64(whole), int64(math.Round(frac*1e6))*1000).UTC()
	return t, t.Year() >= 1 && t.Year() <= 9999
}
