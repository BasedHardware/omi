package chatextras

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const releaseProbe = "omi-release-probe"

func (p Gemini) eligible(ctx context.Context, c apix.Call) bool {
	return p.DisableOptIn || c.Tenant() == releaseProbe || p.Store.TaskEligible(ctx, c)
}

func (p Gemini) taskGate(ctx context.Context, c apix.Call, in apix.Input) apix.Output {
	gate := in.Header("X-Omi-Screen-Task-Gate")
	if gate == "" {
		return apix.Output{}
	}
	switch gate {
	case "passed", "rejected", "fail_open":
		if p.Stopped {
			return nonretry(detail(409, object{"error": "screen_task_stopped"}))
		}
		if (Ports{MinimumBuild: p.MinimumBuild}).low(in) {
			return below()
		}
	}
	if !p.eligible(ctx, c) {
		return nonretry(detail(409, object{"error": "screen_task_not_eligible"}))
	}
	return apix.Output{}
}

func (p Gemini) planGate(ctx context.Context, c apix.Call, r proxyCall, in apix.Input) apix.Output {
	if c.Tenant() == releaseProbe {
		return apix.Output{}
	}
	if r.Embedding {
		if in.Header("X-Omi-Local-Embeddings") == "1" {
			return p.vectorGate(ctx, c, r, false)
		}
		return apix.Output{}
	}
	plan, err := p.Store.ProxyPlan(ctx, c, true)
	if err != nil {
		return detail(503, "plan authorization is temporarily unavailable")
	}
	if plan == "basic" {
		return detail(402, object{"error": "plan_gated", "plan_type": "basic", "reason": "basic_not_entitled"})
	}
	return apix.Output{}
}

func (p Gemini) vectorGate(ctx context.Context, c apix.Call, r proxyCall, wrapped bool) apix.Output {
	plan, err := p.Store.ProxyPlan(ctx, c, false)
	if err != nil {
		const unavailablePlan = "plan authorization is temporarily unavailable"
		if wrapped {
			return r.refusal(503, unavailablePlan, "validation", "plan_unavailable", true)
		}
		return detail(503, unavailablePlan)
	}
	if plan != "basic" {
		return apix.Output{}
	}
	denial := object{"error": "plan_gated", "plan_type": "basic", "reason": "ladder_pro_required", "trigger": "screen_context", "upgrade_plan": "operator"}
	if wrapped {
		return r.invalid(402, denial)
	}
	return detail(402, denial)
}

func embeddingTypes(action string, body object) (document, queries bool) {
	if body == nil {
		return false, true
	}
	items := []any{body}
	if action == batchAction {
		items = list(body["requests"])
	}
	queries = true
	for _, v := range items {
		item := asObject(v)
		if item == nil {
			return false, true
		}
		found := false
		for _, key := range []string{"taskType", "task_type"} {
			if item[key] == nil {
				continue
			}
			found = true
			raw, ok := item[key].(string)
			normalized := strings.ToUpper(strings.TrimSpace(raw))
			document = document || !ok || normalized == "RETRIEVAL_DOCUMENT"
			queries = queries && normalized == "RETRIEVAL_QUERY"
		}
		queries = queries && found
	}
	return document, queries
}

func (p Gemini) embeddingGate(ctx context.Context, c apix.Call, r proxyCall, body object) apix.Output {
	if c.Tenant() == releaseProbe {
		return apix.Output{}
	}
	document, queries := embeddingTypes(r.action, body)
	if !p.EnableOCR && document && (r.Platform == "windows" || r.Platform == "macos") {
		return r.invalid(402, object{"error": "plan_gated", "reason": "cloud_ocr_embedding_disabled"})
	}
	if !queries {
		return p.vectorGate(ctx, c, r, true)
	}
	return apix.Output{}
}

func taskTools(body object) bool {
	names := map[string]bool{}
	for _, v := range list(body["tools"]) {
		tool := asObject(v)
		raw, ok := tool["functionDeclarations"]
		if !ok {
			raw = tool["function_declarations"]
		}
		for _, d := range list(raw) {
			names[stringOf(asObject(d)["name"])] = true
		}
	}
	return names["search_similar"] && names["search_keywords"] && names["no_task_found"] && names["extract_task"] && names["reject_task"]
}

func (p Gemini) legacy(in apix.Input) bool {
	if strings.HasPrefix(strings.ToLower(in.Header("User-Agent")), "omi-windows/") || strings.EqualFold(in.Header("X-Omi-Client-Platform"), "windows") {
		return false
	}
	b := identified(in)
	return b >= 7000 && (p.LegacyBuild == 0 || b < p.LegacyBuild) && (in.Header("X-Omi-Workload") == "extraction" || strings.EqualFold(strings.TrimSpace(in.Header("X-Omi-Lane")), "task_extraction"))
}

func (p Gemini) reserve(ctx context.Context, c apix.Call, in apix.Input, r proxyCall, body object, valid bool) apix.Output {
	if r.Embedding {
		return apix.Output{}
	}
	tasks := taskTools(body)
	if tasks && !p.eligible(ctx, c) {
		return r.quiet(true)
	}
	if r.model != Flash && r.model != Flash38 {
		return apix.Output{}
	}
	if invalid := r.validate(body, valid); invalid.Status != 0 {
		return invalid
	}
	moved := p.Store.OrderMoved(ctx, c)
	if moved && unsupportedLuna(body) || tasks && (moved || p.Pin == Flash38 && r.model == Flash) && p.legacy(in) {
		return r.quiet(false)
	}
	return apix.Output{}
}

func (r proxyCall) quiet(task bool) apix.Output {
	const result = `{"candidates":[{"content":{"role":"model","parts":[{"functionCall":{"name":"no_task_found","args":{"context_summary":"","current_activity":""}}},{"text":"{\"screen_kind\": \"other\", \"context_summary\": \"\", \"current_activity\": \"\", \"tasks\": []}"}]},"finishReason":"STOP"}]}`
	h := r.headers("unselected")
	h["X-Omi-Reservation-State"] = "inactive"
	h["X-Omi-Error-Class"] = "legacy_task_reservation_inactive"
	if !task {
		h["X-Omi-Provider"] = "reservation_policy"
	}
	h["X-Omi-Retryable"] = "false"
	wire := result
	h["Content-Type"] = "application/json"
	if r.stream || r.action == streamAction {
		wire = "data: " + wire + "\n\n"
		h["Content-Type"] = "text/event-stream; charset=utf-8"
	}
	return apix.Output{Status: 200, Raw: []byte(wire), Header: h}
}

func unsupportedPart(v any) bool {
	part := asObject(v)
	if has(part, "fileData") || has(part, "file_data") {
		return true
	}
	for _, name := range []string{"inlineData", "inline_data"} {
		if has(part, name) {
			mime := alt(asObject(part[name]), "mimeType", "mime_type")
			if !slices.Contains([]string{"image/jpeg", "image/gif", "image/png", "image/webp"}, stringOf(mime)) {
				return true
			}
		}
	}
	return !has(part, "text") && !has(part, "functionCall") && !has(part, "functionResponse") && !has(part, "inlineData") && !has(part, "inline_data")
}

func unsupportedLuna(body object) bool {
	config := asObject(alt(body, "generationConfig", "generation_config"))
	if has(config, "responseModalities") || has(config, "response_modalities") {
		mods := list(alt(config, "responseModalities", "response_modalities"))
		if len(mods) != 1 || mods[0] != "TEXT" {
			return true
		}
	}
	if has(body, "tools") && list(body["tools"]) == nil || has(body, "contents") && list(body["contents"]) == nil {
		return true
	}
	for _, v := range list(body["tools"]) {
		tool := asObject(v)
		if len(tool) == 0 {
			return true
		}
		for k := range tool {
			if k != "functionDeclarations" && k != "function_declarations" {
				return true
			}
		}
	}
	return unsupportedContents(body)
}

func unsupportedContents(body object) bool {
	system := asObject(alt(body, "systemInstruction", "system_instruction"))
	if has(system, "parts") && (list(system["parts"]) == nil || slices.ContainsFunc(list(system["parts"]), func(v any) bool { return !has(asObject(v), "text") || unsupportedPart(v) })) {
		return true
	}
	for _, v := range list(body["contents"]) {
		msg := asObject(v)
		if msg == nil || has(msg, "parts") && (list(msg["parts"]) == nil || slices.ContainsFunc(list(msg["parts"]), unsupportedPart)) {
			return true
		}
	}
	return false
}
