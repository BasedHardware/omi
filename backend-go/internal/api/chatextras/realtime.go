package chatextras

import (
	"context"
	"encoding/json"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Realtime mounts just the two customer-backed desktop hub operations.
func Realtime(p Ports) apix.Unit {
	policy := apix.Policy{Headers: []string{"Content-Type"}, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, AuthActivity: apix.AuthWithActivityHooks, Deletion: apix.GateEnforced, Effect: apix.EffectMutation, DataDomain: apix.DomainChat, Surface: apix.SurfaceFirstPartyApp, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), JSONBody: true, MaxBodyBytes: 1 << 20}
	mint := policy
	mint.RateLimit = apix.RateLimit{Name: "realtime:session", Subject: apix.SubjectUID, Max: 360, Window: time.Hour, Outage: apix.OutageRefuse}
	return apix.Unit{Name: "desktop-realtime", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "POST", Pattern: "/v2/realtime/session", Policy: mint, Handle: p.session},
		{Method: "POST", Pattern: "/v2/realtime/usage", Policy: policy, Handle: p.usage},
	}}
}

// MintRequest carries server-selected constraints only.
type MintRequest struct {
	Provider, Model, StartBy, Expires string
	Uses                              int
}

// Secret carries normalized provider fields. Nil Token means absent or malformed.
type Secret struct {
	Token         *string
	Expiry        json.RawMessage
	Status        int
	Code, Message string
}

// Mint creates a single ephemeral secret.
type Mint interface {
	Create(context.Context, apix.Call, MintRequest) (Secret, error)
}

// Session is hashed by the store before writing.
type Session struct {
	Provider, Model, Token, Expires string
	At                              time.Time
}

func problem(status int, reason, msg, provider string, retry bool) apix.Output {
	m := object{"error": msg, "reason": reason, "backend_route": "/v2/realtime/session", "retryable": retry}
	if provider != "" {
		m["provider"] = provider
	}
	return reply(status, m)
}

func upstream(provider string, s Secret) apix.Output {
	lower := strings.ToLower(s.Code + " " + s.Message)
	reason := "provider_mint_rejected"
	switch {
	case s.Status == 429 || strings.Contains(lower, "quota"):
		reason = "provider_quota_exceeded"
	case s.Status == 401 || s.Status == 403 || authenticationFailure(lower):
		reason = "provider_auth_failed"
	case s.Status >= 500:
		reason = "provider_mint_unavailable"
	}
	message := map[string]string{"provider_quota_exceeded": "Realtime provider quota is exhausted", "provider_auth_failed": "Realtime provider authorization failed", "provider_mint_unavailable": "Realtime provider is temporarily unavailable", "provider_mint_rejected": "Realtime provider rejected the request"}
	o := problem(s.Status, reason, message[reason], provider, s.Status == 429 || s.Status >= 500)
	m, ok := o.Body.(object)
	if !ok {
		return o
	}
	m["upstream_status_code"] = s.Status
	switch s.Code {
	case "INVALID_ARGUMENT", "PERMISSION_DENIED", "RESOURCE_EXHAUSTED", "UNAUTHENTICATED", "UNAVAILABLE", "insufficient_quota", "invalid_api_key", "rate_limit_exceeded":
		m["code"] = s.Code
	}
	return o
}

func authenticationFailure(s string) bool {
	for _, v := range []string{"invalid api key", "api key not valid", "authentication", "permission denied"} {
		if strings.Contains(s, v) {
			return true
		}
	}
	return false
}

func (p Ports) session(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	req, o := decodeReport(in.Body, false)
	if o.Status != 0 {
		return o, nil
	}
	if o := p.budget(ctx, c, "desktop_chat_realtime", "desktop"); o.Status != 0 {
		return o, nil
	}
	now := p.Clock.Now().UTC()
	r := MintRequest{Provider: req.Provider}
	missing := "openai mint: no client secret in response"
	switch r.Provider {
	case "openai":
		if !p.OpenAI {
			return response(problem(503, "provider_not_configured", "OpenAI realtime is not configured", "OpenAI", true))
		}
		r.Model = "gpt-realtime-2"
	case "gemini":
		if !p.Gemini {
			return response(problem(503, "provider_not_configured", "Gemini realtime is not configured", "Gemini", true))
		}
		r.Model = "models/gemini-3.1-flash-live-preview"
		r.StartBy = now.Add(2 * time.Minute).Format(time.RFC3339)
		r.Expires = now.Add(30 * time.Minute).Format(time.RFC3339)
		r.Uses = 1
		missing = "gemini mint: no token name in response"
	default:
		return response(problem(400, "bad_provider", `provider must be "openai" or "gemini"`, "", false))
	}
	s, err := p.Mint.Create(ctx, c, r)
	if err != nil {
		return response(problem(502, "provider_mint_transport_error", "Realtime provider request failed", "", true))
	}
	if s.Status != 0 && (s.Status < 200 || s.Status >= 300) {
		return upstream(r.Provider, s), nil
	}
	if s.Token == nil {
		if s.Message == "provider mint response was not an object" {
			missing = s.Message
		}
		return response(problem(502, "provider_mint_transport_error", missing, "", true))
	}
	body := object{"provider": r.Provider, "token": *s.Token}
	if r.Provider == "openai" && s.Expiry != nil {
		raw, e := json.Marshal(s.Expiry)
		if e != nil {
			return response(problem(502, "provider_mint_transport_error", "invalid expiry", "", true))
		}
		r.Expires = string(raw)
	}
	if r.Expires != "" {
		body["expires_at"] = r.Expires
	}
	// Recording is best effort after a successful mint.
	if e := p.Store.Session(ctx, c, Session{r.Provider, r.Model, *s.Token, r.Expires, p.Clock.Now().UTC()}); e != nil {
		return response(reply(200, body))
	}
	return response(reply(200, body))
}

// Usage holds one normalized turn. Empty TurnID selects historical counting.
type Usage struct {
	TurnID                string
	Input, Output, Cached int64
	Cost                  float64
	At                    time.Time
}

type report struct {
	Provider, Turn                         string
	Text, Audio, Cached, OutText, OutAudio int64
}

func (r report) normalize() Usage {
	t, a, k := max(r.Text, 0), max(r.Audio, 0), max(r.Cached, 0)
	x, y := max(r.OutText, 0), max(r.OutAudio, 0)
	cost := float64(t)*0.75 + float64(a)*3 + float64(x)*4.5 + float64(y)*12
	if r.Provider == "openai" {
		ct := min(t, k)
		ca := min(a, k-ct)
		cost = float64(t-ct)*4 + float64(a-ca)*32 + float64(ct+ca)*0.4 + float64(x)*24 + float64(y)*64
	}
	return Usage{TurnID: r.Turn, Input: t + a, Output: x + y, Cached: k, Cost: math.Round(cost) / 1e6}
}

func (p Ports) usage(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	r, invalid := decodeReport(in.Body, true)
	if invalid.Status != 0 {
		return invalid, nil
	}
	o := p.budget(ctx, c, "desktop_realtime_turn", "desktop")
	if o.Status != 0 {
		return o, nil
	}
	u := r.normalize()
	if u.Input < 0 || u.Output < 0 || u.Input > math.MaxInt64-u.Output || u.Input+u.Output > math.MaxInt64-u.Cached {
		return response(reply(502, nil))
	}
	if u.Input+u.Output+u.Cached > 0 {
		u.At = p.Clock.Now().UTC()
		if err := p.Store.Record(ctx, c, u); err != nil {
			return response(reply(502, nil))
		}
	}
	return response(reply(204, nil))
}
