package chatextras

import (
	"context"
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Flash and Flash38 share one reserved order.
const (
	Flash           = "gemini-2.5-flash"
	Flash38         = "gemini-3.8-flash"
	embeddingModel  = "gemini-embedding-001"
	batchAction     = "batchEmbedContents"
	embeddingAction = "embedContent"
	streamAction    = "streamGenerateContent"
)

// ProxyStore uses the customer account for vector access and the desktop account for generation.
type ProxyStore interface {
	Hit(context.Context, apix.Call, string, int) (int64, int64, error)
	ProxyPlan(context.Context, apix.Call, bool) (string, error)
	TaskEligible(context.Context, apix.Call) bool
	OrderMoved(context.Context, apix.Call) bool
}

// ProxyRequest contains the managed gateway contract after desktop translation.
type ProxyRequest struct {
	ID, Lane, Platform string
	Payload            object
	Embedding, Flex    bool
}

// ProxyGateway sends either one JSON request or a stream of decoded data events.
type ProxyGateway interface {
	Proxy(context.Context, apix.Call, ProxyRequest, func([]byte) error) (int, []byte, error)
	RequestID(string, int) string
}

// Gemini serves the company-paid proxy with a pinned Vertex reservation.
type Gemini struct {
	Store                                ProxyStore
	Provider                             ProxyGateway
	BYOK                                 []string
	Pin                                  string
	Stopped                              bool
	MinimumBuild, LegacyBuild            int
	DisableOptIn, DisableFlex, EnableOCR bool
}

// Unit registers both desktop proxy transports.
func (p Gemini) Unit() apix.Unit {
	headers := []string{"X-Omi-Request-Id", "X-Request-Id", "X-Omi-Lane", "X-Omi-Workload", "X-Omi-Client-Platform", "X-Omi-Local-Embeddings", "X-Omi-Screen-Task-Gate", "X-App-Platform", "X-App-Build", "X-App-Version", "User-Agent"}
	policy := apix.Policy{Headers: append(headers, p.BYOK...), Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, AuthActivity: apix.AuthWithActivityHooks, Deletion: apix.GateEnforced, Effect: apix.EffectMutation, DataDomain: apix.DomainChat, Surface: apix.SurfaceFirstPartyApp, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), MaxBodyBytes: 5 << 20}
	u := apix.Unit{Name: "desktop-gemini", Reasons: Reasons()}
	for _, prefix := range []string{"gemini", "gemini-stream"} {
		u.Routes = append(u.Routes, apix.Route{Method: "POST", Pattern: "/v1/proxy/" + prefix + "/{path...}", Policy: policy, Handle: func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			return p.serve(ctx, c, in, prefix == "gemini-stream"), nil
		}})
	}
	return u
}

type proxyCall struct {
	ProxyRequest
	model, action, route string
	stream               bool
}

func proxyPath(path string) (model, action, route string) {
	raw, act, _ := strings.Cut(strings.ReplaceAll(path, "gemini-3-flash-preview", Flash), ":")
	m, ok := strings.CutPrefix(raw, "models/")
	if !ok {
		return "", "", ""
	}
	if m == embeddingModel && (act == embeddingAction || act == batchAction) {
		return m, act, "omi:auto:gemini-embeddings"
	}
	if act != "generateContent" && act != streamAction {
		return "", "", ""
	}
	switch m {
	case Flash:
		route = "omi:auto:desktop-vertex-flash"
	case Flash38:
		route = "omi:auto:desktop-vertex-flash-38"
	case "gemini-2.5-pro":
		route = "omi:auto:desktop-vertex-pro"
	case "gemini-3.1-flash-lite":
		route = "omi:auto:desktop-vertex-target"
	case "gemini-2.5-flash-lite":
		route = "omi:auto:desktop-vertex-flash-lite"
	case "gpt-6-luna":
		route = "omi:auto:desktop-luna"
	}
	return m, act, route
}

func proxyLane(v string) string {
	switch s := strings.ToLower(strings.TrimSpace(v)); s {
	case "task_extraction", "focus", "dictation", "suggestions", "live_notes", "screen_synthesis", "memory", "insight", "goals", "task_dedup", "task_prioritization", "home_suggestions", "embedding":
		return s
	}
	return "unknown"
}

func proxyPlatform(in apix.Input) string {
	if len(in.HeaderValues("X-Omi-Client-Platform")) > 0 {
		switch v := strings.ToLower(strings.TrimSpace(in.Header("X-Omi-Client-Platform"))); v {
		case "linux":
			return "other"
		case "windows", "macos", "other":
			return v
		}
		return "unknown"
	}
	switch s := strings.ToLower(strings.TrimSpace(in.Header("X-App-Platform"))); s {
	case "windows", "macos":
		return s
	case "android", "ios", "linux", "web", "mobile":
		return "other"
	case "":
	default:
		return "unknown"
	}
	ua := strings.ToLower(in.Header("User-Agent"))
	if strings.Contains(ua, "openai/js") {
		return "unknown"
	}
	if strings.Contains(ua, "darwin/") || strings.Contains(ua, "cfnetwork/") {
		return "macos"
	}
	if strings.Contains(ua, "electron/") && strings.Contains(ua, "windows") {
		return "windows"
	}
	if strings.HasPrefix(ua, "dart/") || strings.Contains(ua, "dart:io") {
		return "other"
	}
	return "unknown"
}

func (p Gemini) serve(ctx context.Context, c apix.Call, in apix.Input, stream bool) apix.Output {
	if p.Provider == nil || slices.ContainsFunc(p.BYOK, func(h string) bool { return in.Header(h) != "" }) {
		return detail(503, "Service temporarily unavailable. Please try again.")
	}
	if !stream {
		if denied := p.taskGate(ctx, c, in); denied.Status != 0 {
			return denied
		}
	}
	var r proxyCall
	r.stream = stream
	r.model, r.action, r.route = proxyPath(in.Path("path"))
	r.Embedding = r.model == embeddingModel
	r.Lane = proxyLane(in.Header("X-Omi-Lane"))
	r.Platform = proxyPlatform(in)
	id := in.Header("X-Omi-Request-Id")
	if id == "" {
		id = in.Header("X-Request-Id")
	}
	r.ID = p.Provider.RequestID(id, 0)
	if r.route == "" {
		return r.invalid(403, "Gemini model or action is not allowed")
	}
	if denied := p.planGate(ctx, c, r, in); denied.Status != 0 {
		return denied
	}
	var raw any
	valid := decode(in.Body, &raw, false)
	body := asObject(raw)
	if r.Embedding {
		if denied := p.embeddingGate(ctx, c, r, body); denied.Status != 0 {
			return denied
		}
	}
	if forbiddenQuery(in) {
		return r.invalid(400, "Provider credential query parameters are not allowed")
	}
	if refused := p.reserve(ctx, c, in, r, body, valid); refused.Status != 0 {
		return refused
	}
	if denied := p.meter(ctx, c, r); denied.Status != 0 {
		return denied
	}
	if invalid := r.validate(body, valid); invalid.Status != 0 {
		invalid.Header["X-Omi-Failure-Phase"] = "metering"
		return invalid
	}
	return p.dispatch(ctx, c, r, body, in.Header("X-Omi-Workload"))
}

func forbiddenQuery(in apix.Input) bool {
	names, err := in.QueryNames()
	if err != nil {
		return true
	}
	for _, n := range names {
		switch strings.ToLower(n) {
		case "key", "access_token", "oauth_token":
			return true
		}
	}
	return false
}

func (p Gemini) dispatch(ctx context.Context, c apix.Call, r proxyCall, body object, workload string) apix.Output {
	if r.Embedding {
		deadline, cancel := context.WithTimeout(ctx, 75*time.Second)
		defer cancel()
		return p.embed(deadline, c, r, body)
	}
	r.Payload = r.chatBody(body)
	if r.stream {
		h := r.headers("llm_gateway")
		h["Content-Type"] = "text/event-stream; charset=utf-8"
		return apix.Output{Header: h, StreamWithCall: p.geminiStream(r)}
	}
	work := strings.ToLower(strings.TrimSpace(workload))
	r.Flex = !p.DisableFlex && (work == "maintenance" || work == "extraction") && r.Payload["tools"] == nil && (r.model == Flash || r.model == Flash38 || r.model == "gemini-2.5-flash-lite")
	out, failed := p.run(ctx, c, r)
	if failed.Status != 0 {
		return failed
	}
	return apix.Output{Header: r.headers("llm_gateway"), Body: r.completion(out)}
}

func (r proxyCall) headers(provider string) map[string]string {
	return map[string]string{"X-Request-Id": r.ID, "X-Omi-Request-Id": r.ID, "X-Omi-Provider": provider}
}

func (r proxyCall) refusal(status int, body any, phase, code string, retry bool) apix.Output {
	out := detail(status, body)
	h := r.headers("unselected")
	h["X-Omi-Error-Class"] = code
	h["X-Omi-Failure-Phase"] = phase
	h["X-Omi-Retryable"] = strconv.FormatBool(retry)
	out.Header = h
	return out
}

func (r proxyCall) invalid(status int, body any) apix.Output {
	return r.refusal(status, body, "validation", "validation_rejected", false)
}

func (p Gemini) meter(ctx context.Context, c apix.Call, r proxyCall) apix.Output {
	for _, limit := range []struct {
		key, msg string
		max      int64
		seconds  int
	}{
		{"desktop_gemini_burst", "Gemini request rate limit exceeded", 30, 60},
		{"desktop_gemini_daily", "Gemini daily request limit exceeded", 1500, 86400},
	} {
		count, ttl, err := p.Store.Hit(ctx, c, limit.key, limit.seconds)
		if err != nil {
			return r.refusal(503, "Gemini rate limiter is unavailable", "metering", "validation_rejected", false)
		}
		if count > limit.max {
			out := r.refusal(429, limit.msg, "metering", "rate_limited", limit.seconds == 60)
			out.Header["Retry-After"] = strconv.FormatInt(ttl, 10)
			return out
		}
	}
	return apix.Output{}
}

func nonnegative(v any) (float64, bool) {
	switch n := v.(type) {
	case json.Number:
		f, err := n.Float64()
		return f, err == nil && f >= 0 && f == float64(int64(f))
	case string:
		u, err := strconv.ParseUint(n, 10, 64)
		return float64(u), err == nil
	}
	return 0, false
}

func (r proxyCall) validate(body object, valid bool) apix.Output {
	if !valid {
		return r.invalid(400, "Request body must be valid JSON")
	}
	if body == nil {
		return r.invalid(400, "Request body must be a JSON object")
	}
	if !r.Embedding {
		for _, cfg := range []object{body, asObject(body["generationConfig"]), asObject(body["generation_config"])} {
			for _, name := range []string{"candidate_count", "candidateCount"} {
				if n, ok := nonnegative(cfg[name]); ok && n > 1 {
					return r.invalid(400, "candidate_count must be 1 or absent")
				}
			}
		}
	}
	return apix.Output{}
}
