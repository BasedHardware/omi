package synchttp

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ResumeCheck identifies a parked recording. A positive check never bypasses upload admission.
type ResumeCheck struct {
	Conversation, Session string
	NoStoredReason        bool
}

// RecordingKey applies the same UTF-8 byte limit to request and stored identifiers.
func RecordingKey(id string) bool {
	return id != "" && id != "." && id != ".." && id != "-" && len(id) <= 256 && strings.TrimSpace(id) == id && !strings.Contains(id, "/")
}

func resumeFields(body []byte) (ResumeCheck, output) {
	m, o := bodyModel(body)
	if o.Status != 0 {
		return ResumeCheck{}, o
	}
	key := func(name string) string {
		v := m.text(m.data, name, 0, "", "body")
		if _, ok := m.data[name].(string); ok && !RecordingKey(v) {
			m.problem([]any{"body", name}, "value_error", "Value error, Invalid recording key", v, fields{"error": fields{}})
		}
		return v
	}
	q := ResumeCheck{Conversation: key("conversation_id"), Session: key("recording_session_id")}
	if v, exists := m.data["no_stored_reason"]; exists {
		var ok bool
		if q.NoStoredReason, ok = v.(bool); !ok {
			m.problem([]any{"body", "no_stored_reason"}, "bool_type", "Input should be a valid boolean", v, nil)
		}
	}
	for k, v := range m.data {
		if k != "conversation_id" && k != "recording_session_id" && k != "no_stored_reason" {
			m.problem([]any{"body", k}, "extra_forbidden", "Extra inputs are not permitted", v, nil)
		}
	}
	return q, m.result()
}

// PrivacyUnit charges the shared polling budget only after validating the body.
func PrivacyUnit(cache Cache, check func(context.Context, apix.Call, ResumeCheck) (bool, error)) apix.Unit {
	policy := routePolicy("POST", wait)
	policy.AuthActivity = apix.AuthWithActivityHooks
	policy.Headers = nil
	policy.DataDomain = apix.DomainSyncAudio
	p := Ports{Cache: cache}
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			q, o := resumeFields(in.Body)
			if o.Status != 0 {
				return o, nil
			}
			if o = p.throttle(ctx, c, "Sync job polling too frequent; retry later", false); o.Status != 0 {
				return o, nil
			}
			allowed, err := check(ctx, c, q)
			switch {
			case errors.Is(err, ErrPrivacyBlocked):
				o = reply(200, fields{"allowed": false})
			case err != nil:
				o = detail(503, "Sync privacy check unavailable")
				o.Header = headers{"Retry-After": "60"}
			default:
				o = reply(200, fields{"allowed": allowed})
			}
			return o, nil
		}, func(o output) output { return o })
	return apix.Unit{Name: "synchttp-privacy-check", Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{{Method: "POST", Pattern: local + "/privacy-check", Policy: policy, Handle: handle}}}
}
