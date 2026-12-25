package chatextras

import (
	"context"
	"encoding/json"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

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
	o := problem(s.Status, reason, s.Message, provider, s.Status == 429 || s.Status >= 500)
	m, ok := o.Body.(object)
	if !ok {
		return o
	}
	m["upstream_status_code"] = s.Status
	if s.Code != "" {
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

var appVersion = regexp.MustCompile(`^([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})(?:\+[0-9]+)?$`)

// parseVersion reads three version parts. The build after a plus sign is not compared.
func parseVersion(text string) ([]int, bool) {
	match := appVersion.FindStringSubmatch(text)
	if match == nil {
		return nil, false
	}
	parts := make([]int, 0, 3)
	for _, digits := range match[1:] {
		n, err := strconv.Atoi(digits)
		if err != nil {
			return nil, false
		}
		parts = append(parts, n)
	}
	return parts, true
}

// olderThanMinimum is false unless the platform has a minimum and both versions can be read.
func (p Ports) olderThanMinimum(platform, version string) bool {
	minimum, set := parseVersion(strings.TrimSpace(p.OpenAIMinVersions[strings.ToLower(platform)]))
	current, known := parseVersion(version)
	return set && known && slices.Compare(current, minimum) < 0
}

func (p Ports) session(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	var req struct {
		Provider *string `json:"provider"`
	}
	if !decode(in.Body, &req, false) || req.Provider == nil {
		return realtimeInvalid(in.Body), nil
	}
	if _, o := p.budget(ctx, c, "desktop_chat_realtime", "desktop"); o.Status != 0 {
		return o, nil
	}
	now := p.Clock.Now().UTC()
	r := MintRequest{Provider: *req.Provider}
	missing := "openai mint: no client secret in response"
	switch r.Provider {
	case "openai":
		// Installed apps switch to Gemini on this answer. Windows repeats a 503 for 32 seconds first, but not a 502.
		if p.olderThanMinimum(in.Header("X-App-Platform"), in.Header("X-App-Version")) {
			return response(problem(502, "provider_not_configured", "OpenAI realtime is not configured", "OpenAI", true))
		}
		if !p.OpenAI {
			return response(problem(503, "provider_not_configured", "OpenAI realtime is not configured", "OpenAI", true))
		}
		r.Model = "gpt-realtime-2.1"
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
		return response(problem(502, "provider_mint_transport_error", "provider mint transport error", "", true))
	}
	if s.Status >= 300 {
		return upstream(r.Provider, s), nil
	}
	if s.Token == nil {
		return response(problem(502, "provider_mint_transport_error", missing, "", true))
	}
	body := object{"provider": r.Provider, "token": *s.Token, "model": r.Model}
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
	TurnID, Plan          string
	Input, Output, Cached int64
	Cost                  float64
	At                    time.Time
}

type report struct {
	Provider *string `json:"provider"`
	Model    string  `json:"model"`
	Turn     string  `json:"turn_id"`
	Text     int64   `json:"input_text_tokens"`
	Audio    int64   `json:"input_audio_tokens"`
	Cached   int64   `json:"input_cached_tokens"`
	OutText  int64   `json:"output_text_tokens"`
	OutAudio int64   `json:"output_audio_tokens"`
	Context  string  `json:"context_plan_id"`
	Stable   string  `json:"stable_cache_identity"`
	Dynamic  string  `json:"dynamic_context_identity"`
	Replaced flag    `json:"context_cache_replaced"`
}

func (r report) normalize() Usage {
	t, a, k := max(r.Text, 0), max(r.Audio, 0), max(r.Cached, 0)
	x, y := max(r.OutText, 0), max(r.OutAudio, 0)
	cost := float64(t)*0.75 + float64(a)*3 + float64(x)*4.5 + float64(y)*12
	if *r.Provider == "openai" {
		ct := min(t, k)
		ca := min(a, k-ct)
		cost = float64(t-ct)*4 + float64(a-ca)*32 + float64(ct+ca)*0.4 + float64(x)*24 + float64(y)*64
	}
	return Usage{TurnID: r.Turn, Input: t + a, Output: x + y, Cached: k, Cost: math.Round(cost) / 1e6}
}

func (p Ports) usage(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	var r report
	if !decode(in.Body, &r, false) || r.Provider == nil || hasNull(in.Body, "model", "turn_id", "input_text_tokens", "input_audio_tokens", "input_cached_tokens", "output_text_tokens", "output_audio_tokens", "context_plan_id", "stable_cache_identity", "dynamic_context_identity", "context_cache_replaced") {
		return realtimeInvalid(in.Body), nil
	}
	b, o := p.budget(ctx, c, "desktop_realtime_turn", "desktop")
	if o.Status != 0 {
		return o, nil
	}
	u := r.normalize()
	if u.Input < 0 || u.Output < 0 || u.Input > math.MaxInt64-u.Output || u.Input+u.Output > math.MaxInt64-u.Cached {
		return response(reply(502, nil))
	}
	if u.Input+u.Output+u.Cached > 0 {
		u.Plan = b.Plan
		u.At = p.Clock.Now().UTC()
		if err := p.Store.Record(ctx, c, u); err != nil {
			return response(reply(502, nil))
		}
	}
	return response(reply(204, nil))
}
