package chatextras

import (
	"bytes"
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

const (
	// openAIRealtimeModel is given to clients that take the model name from the response.
	openAIRealtimeModel = "gpt-realtime-2.1"
	// openAIBuiltInModel is compiled into apps released before the response named a model.
	// OpenAI binds a client secret to a model, so theirs must keep matching what they dial.
	openAIBuiltInModel = "gpt-realtime-2"
	geminiLiveModel    = "models/gemini-3.1-flash-live-preview"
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

var appVersion = regexp.MustCompile(`^v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:\+(\d{1,9}))?(?:[-+].*)?$`)

// parseAppVersion is Python's parse_app_version: major, minor, patch and build (0 when
// absent), or nil for anything that is not clearly a version.
func parseAppVersion(text string) []int {
	m := appVersion.FindStringSubmatch(strings.TrimSpace(text))
	if m == nil {
		return nil
	}
	out := make([]int, 0, 4)
	for _, part := range m[1:] {
		n, err := strconv.Atoi(part)
		if err != nil {
			n = 0 // only an absent build fails to parse
		}
		out = append(out, n)
	}
	return out
}

// tooOldForOpenAI reports an app below the minimum for OpenAI voice. One that sends no
// readable version is; a minimum that is unset or unreadable refuses no one.
func (p Ports) tooOldForOpenAI(in apix.Input) bool {
	minimum := parseAppVersion(p.OpenAIVoiceMinimum[strings.ToLower(strings.TrimSpace(in.Header("X-App-Platform")))])
	return minimum != nil && slices.Compare(parseAppVersion(in.Header("X-App-Version")), minimum) < 0
}

// openAIModel is the model to mint for this app, or "" to refuse it OpenAI voice. Installed
// apps answer that refusal by switching to Gemini voice. Apps that take the model from the
// response are all newer than the ones the minimum is for.
func (p Ports) openAIModel(in apix.Input, serverModel bool) string {
	switch {
	case !p.OpenAI:
		return ""
	case serverModel:
		return openAIRealtimeModel
	case p.tooOldForOpenAI(in):
		return ""
	}
	return openAIBuiltInModel
}

func (p Ports) session(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	var req struct {
		Provider *string `json:"provider"`
		// ServerModel is true from apps that connect to the model named in the response.
		ServerModel bool `json:"server_model"`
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
		r.Model = p.openAIModel(in, req.ServerModel)
		if r.Model == "" {
			return response(problem(503, "provider_not_configured", "OpenAI realtime is not configured", "OpenAI", true))
		}
	case "gemini":
		if !p.Gemini {
			return response(problem(503, "provider_not_configured", "Gemini realtime is not configured", "Gemini", true))
		}
		r.Model = geminiLiveModel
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
	body := object{"provider": r.Provider, "token": *s.Token, "model": strings.TrimPrefix(r.Model, "models/")}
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
	Provider                               *string
	Turn, Model                            string
	Text, Audio, Cached, OutText, OutAudio int64
	overflow                               bool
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
	r, invalid := decodeReport(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf}))
	if invalid.Status != 0 {
		return invalid, nil
	}
	b, o := p.budget(ctx, c, "desktop_realtime_turn", "desktop")
	if o.Status != 0 {
		return o, nil
	}
	u := r.normalize()
	if r.overflow || u.Input < 0 || u.Output < 0 || u.Input > math.MaxInt64-u.Output || u.Input+u.Output > math.MaxInt64-u.Cached {
		return response(reply(502, nil))
	}
	if u.Input+u.Output+u.Cached > 0 {
		u.Plan = b.UsagePlan
		u.At = p.Clock.Now().UTC()
		if err := p.Store.Record(ctx, c, u); err != nil {
			return response(reply(502, nil))
		}
	}
	return response(reply(204, nil))
}

// RealtimeUsage registers client telemetry separately from session minting.
func RealtimeUsage(p Ports) apix.Unit {
	policy := apix.Policy{
		Headers: []string{"Content-Type"}, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		AuthActivity: apix.AuthWithActivityHooks, Deletion: apix.GateEnforced, Effect: apix.EffectMutation,
		DataDomain: apix.DomainChat, Surface: apix.SurfaceFirstPartyApp, Timeout: apix.TimeoutDefault,
		RateLimit: apix.NoRateLimit(), JSONBody: true, MaxBodyBytes: 1 << 20,
	}
	return apix.Unit{Name: "desktop-realtime", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "POST", Pattern: "/v2/realtime/usage", Policy: policy, Handle: p.reportUsage},
	}}
}

func (p Ports) reportUsage(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	media, _, _ := strings.Cut(in.Header("Content-Type"), ";")
	main, sub, _ := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
	if len(in.Body) > 0 && (main != "application" || (sub != "json" && !strings.HasSuffix(sub, "+json"))) {
		return fieldError("", "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", string(in.Body)), nil
	}
	return p.usage(ctx, c, in)
}
