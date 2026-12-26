package appscatalog

import (
	"encoding/json"
	"slices"
	"sort"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

// ListFields are the stored fields a list view serves: every field of AppBaseModel. A
// catalog query projects to them, and the shared cache holds nothing else.
func ListFields() []string {
	return []string{
		"id", "name", "uid", "private", "approved", "status", "category", "author", "description", "image",
		"capabilities", "username", "connected_accounts", "external_integration", "rating_avg", "rating_count",
		"enabled", "trigger_workflow_memories", "installs", "score", "proactive_notification", "created_at",
		"is_paid", "price", "payment_plan", "payment_link", "is_user_paid", "thumbnails", "thumbnail_urls",
		"is_influencer", "is_popular", "official", "chat_tools", "source_code_url", "disabled",
		"disabled_reason", "disabled_at", "disabled_error",
	}
}

func credentialField(name string) bool {
	switch name {
	case "mcp_oauth_tokens", "oauth_tokens", "client_secret", "oauth_client_secret", "mcp_oauth_client_secret",
		"access_token", "oauth_access_token", "refresh_token", "oauth_refresh_token", "code_verifier",
		"pkce_verifier", "pkce_code_verifier":
		return true
	}
	return false
}

func reducedAway(name string) bool {
	switch name {
	case "reviews", "user_review", "persona_prompt", "chat_prompt", "memory_prompt", "payment_product_id",
		"payment_price_id", "payment_link_id", "twitter", "email", "money_made", "usage_count":
		return true
	}
	return false
}

// generatedPromptMark is a heading in every persona prompt Python generates (GENERATED_PROMPT_MARK in models/app.py).
const generatedPromptMark = "Personal Facts and Context:"

// unusedPersonaPrompt reports a generated persona prompt that the app's capabilities do not use.
func unusedPersonaPrompt(fields map[string]any) bool {
	prompt, ok := fields["persona_prompt"].(string)
	if !ok || !strings.Contains(prompt, generatedPromptMark) {
		return false
	}
	capabilities, ok := fields["capabilities"].([]any)
	return !ok || !slices.Contains(capabilities, any("persona"))
}

// Redact copies a stored app without its server-side credentials, at the top level and at
// any depth of its integration, or an unused persona prompt.
func Redact(fields map[string]any) map[string]any {
	out, _ := redactApp(fields)
	return out
}

func redactApp(fields map[string]any) (map[string]any, bool) {
	var credentials bool
	out := make(map[string]any, len(fields))
	for key, value := range fields {
		switch {
		case credentialField(key):
			credentials = true
		case key == "persona_prompt" && unusedPersonaPrompt(fields):
		case key == "external_integration":
			out[key] = redactNested(value, &credentials)
		default:
			out[key] = value
		}
	}
	return out, credentials
}

func redactNested(value any, credentials *bool) any {
	switch v := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			if credentialField(key) {
				*credentials = true
			} else {
				out[key] = redactNested(item, credentials)
			}
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = redactNested(item, credentials)
		}
		return out
	default:
		return value
	}
}

// Reduce is the form of an app the shared cache holds: redacted, without the fields only
// the detail view serves.
func Reduce(fields map[string]any) map[string]any {
	out := Redact(fields)
	for key := range out {
		if reducedAway(key) {
			delete(out, key)
		}
	}
	return out
}

// reader reads typed fields out of a stored document and remembers whether any refused.
type reader struct {
	fields map[string]any
	bad    bool
}

func (r *reader) refuse() { r.bad = true }

func (r *reader) text(key string) string {
	value, ok := r.fields[key].(string)
	if !ok {
		r.refuse()
	}
	return value
}

func (r *reader) textOr(key, fallback string) string {
	if _, present := r.fields[key]; !present {
		return fallback
	}
	return r.text(key)
}

func (r *reader) optText(key string) *string {
	switch value := r.fields[key].(type) {
	case nil:
		return nil
	case string:
		return &value
	default:
		r.refuse()
		return nil
	}
}

func asBool(v any) (value, ok bool) {
	switch b := v.(type) {
	case bool:
		return b, true
	case int64:
		return b == 1, b == 0 || b == 1
	case float64:
		return b == 1, b == 0 || b == 1
	case string:
		parsed, issue := rules.QueryBool("", b)
		return parsed, issue == nil
	default:
		return false, false
	}
}

func (r *reader) flag(key string, fallback bool) bool {
	raw, present := r.fields[key]
	if !present {
		return fallback
	}
	value, ok := asBool(raw)
	if !ok {
		r.refuse()
	}
	return value
}

// optFlag reads an optional flag that defaults to false; a stored null stays null.
func (r *reader) optFlag(key string) *bool {
	raw, present := r.fields[key]
	switch {
	case !present:
		return new(bool)
	case raw == nil:
		return nil
	}
	value, ok := asBool(raw)
	if !ok {
		r.refuse()
		return nil
	}
	return &value
}

func asFloat(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, true
	case int64:
		return float64(n), true
	case string:
		parsed, err := strconv.ParseFloat(strings.TrimSpace(n), 64)
		return parsed, err == nil
	default:
		return 0, false
	}
}

func (r *reader) optFloat(key string, fallback *float64) *float64 {
	raw, present := r.fields[key]
	switch {
	case !present:
		return fallback
	case raw == nil:
		return nil
	}
	value, ok := asFloat(raw)
	if !ok {
		r.refuse()
		return nil
	}
	return &value
}

func (r *reader) whole(key string) int64 {
	raw, present := r.fields[key]
	if !present {
		return 0
	}
	value, ok := asFloat(raw)
	if !ok || value != float64(int64(value)) {
		r.refuse()
		return 0
	}
	return int64(value)
}

// texts reads a list of strings. A missing field is an empty list; a stored null is nil
// when nullable and refused otherwise.
func (r *reader) texts(key string, nullable bool) []string {
	raw, present := r.fields[key]
	if !present {
		return []string{}
	}
	if raw == nil {
		if !nullable {
			r.refuse()
		}
		return nil
	}
	list, ok := raw.([]any)
	if !ok {
		r.refuse()
		return nil
	}
	out := make([]string, 0, len(list))
	for _, item := range list {
		text, isText := item.(string)
		if !isText {
			r.refuse()
			return nil
		}
		out = append(out, text)
	}
	return out
}

// set reads a required set of strings: sorted, without repeats.
func (r *reader) set(key string) []string {
	if _, present := r.fields[key]; !present {
		r.refuse()
		return nil
	}
	return uniqueSorted(r.texts(key, false))
}

func uniqueSorted(values []string) []string {
	out := append([]string{}, values...)
	sort.Strings(out)
	kept := out[:0]
	for i, value := range out {
		if i == 0 || value != out[i-1] {
			kept = append(kept, value)
		}
	}
	return kept
}

func (r *reader) stamp(key string) *rules.Stamp {
	raw := r.fields[key]
	if raw == nil {
		return nil
	}
	stamp, ok := rules.ParseStamp(raw)
	if !ok {
		r.refuse()
		return nil
	}
	return &stamp
}

func (r *reader) object(key string) (map[string]any, bool) {
	raw := r.fields[key]
	if raw == nil {
		return nil, false
	}
	object, ok := raw.(map[string]any)
	if !ok {
		r.refuse()
	}
	return object, ok
}

// BuildApp validates a stored app against the wire model, as Python's App(**record) does.
// ok is false for a record the model refuses: a list leaves it out and detail answers not
// found. Credentials are not read: they have no field on the model.
func BuildApp(fields map[string]any) (app App, ok bool) {
	r := &reader{fields: fields}
	zero := 0.0
	app = App{
		ID: r.text("id"), Name: r.text("name"), Owner: r.optText("uid"),
		Private: r.flag("private", false), Approved: r.flag("approved", false), Status: r.textOr("status", "approved"),
		Category: r.text("category"), Author: r.text("author"), Description: r.text("description"),
		Image: r.text("image"), Capabilities: r.set("capabilities"), Username: r.optText("username"),
		ConnectedAccounts: r.texts("connected_accounts", false), RatingAvg: r.optFloat("rating_avg", &zero),
		RatingCount: r.whole("rating_count"), Enabled: r.flag("enabled", false),
		TriggerWorkflowMemories: r.flag("trigger_workflow_memories", true), Installs: r.whole("installs"),
		Score: r.optFloat("score", nil), CreatedAt: r.stamp("created_at"), IsPaid: r.optFlag("is_paid"),
		Price: r.optFloat("price", &zero), PaymentPlan: r.optText("payment_plan"),
		PaymentLink: r.optText("payment_link"), IsUserPaid: r.optFlag("is_user_paid"),
		Thumbnails: r.texts("thumbnails", true), ThumbnailURLs: r.texts("thumbnail_urls", true),
		IsInfluencer: r.optFlag("is_influencer"), IsPopular: r.optFlag("is_popular"),
		Official: r.optFlag("official"), SourceCodeURL: r.optText("source_code_url"),
		Disabled: r.optFlag("disabled"), DisabledReason: r.optText("disabled_reason"),
		DisabledAt: r.optText("disabled_at"), DisabledError: r.optText("disabled_error"),
		Detail: Detail{
			GeneratedPersona: generatedPrompt(fields),
			Email:            r.optText("email"), MemoryPrompt: r.optText("memory_prompt"), ChatPrompt: r.optText("chat_prompt"),
			PersonaPrompt: r.optText("persona_prompt"), PaymentProductID: r.optText("payment_product_id"),
			PaymentPriceID: r.optText("payment_price_id"), PaymentLinkID: r.optText("payment_link_id"),
		},
	}
	app.Integration = buildIntegration(r)
	app.Notification = buildNotification(r)
	app.ChatTools = buildChatTools(r)
	if twitter, present := r.object("twitter"); present {
		app.Detail.Twitter = twitter
	}
	return app, !r.bad
}

func buildIntegration(parent *reader) *Integration {
	fields, present := parent.object("external_integration")
	if !present {
		return nil
	}
	r := &reader{fields: fields}
	integration := &Integration{
		TriggersOn: r.optText("triggers_on"), WebhookURL: r.optText("webhook_url"),
		SetupCompletedURL:         r.optText("setup_completed_url"),
		SetupInstructionsFilePath: r.optText("setup_instructions_file_path"),
		IsInstructionsURL:         r.flag("is_instructions_url", true), AppHomeURL: r.optText("app_home_url"),
		ChatToolsManifestURL: r.optText("chat_tools_manifest_url"),
		ChatMessagesEnabled:  r.flag("chat_messages_enabled", false),
		ChatMessagesTarget:   r.textOr("chat_messages_target", "app"),
		ChatMessagesNotify:   r.flag("chat_messages_notify", false), MCPServerURL: r.optText("mcp_server_url"),
		MCPSignInRequired: r.flag("mcp_sign_in_required", false),
	}
	if target := integration.ChatMessagesTarget; target != "main" && target != "app" {
		r.refuse()
	}
	integration.AuthSteps, integration.AuthStepsNull = buildAuthSteps(r)
	integration.Actions, integration.ActionsNull = buildActions(r)
	if r.bad {
		parent.refuse()
	}
	return integration
}

// objects reads a list of objects; null reports a stored null.
func (r *reader) objects(key string) (list []map[string]any, null bool) {
	raw, present := r.fields[key]
	if !present {
		return nil, false
	}
	if raw == nil {
		return nil, true
	}
	items, ok := raw.([]any)
	if !ok {
		r.refuse()
		return nil, false
	}
	for _, item := range items {
		object, isObject := item.(map[string]any)
		if !isObject {
			r.refuse()
			return nil, false
		}
		list = append(list, object)
	}
	return list, false
}

func buildAuthSteps(r *reader) (steps []AuthStep, null bool) {
	list, null := r.objects("auth_steps")
	steps = make([]AuthStep, 0, len(list))
	for _, fields := range list {
		step := &reader{fields: fields}
		steps = append(steps, AuthStep{Name: step.text("name"), URL: step.text("url")})
		if step.bad {
			r.refuse()
		}
	}
	return steps, null
}

func buildActions(r *reader) (actions []string, null bool) {
	list, null := r.objects("actions")
	actions = make([]string, 0, len(list))
	for _, fields := range list {
		action, isText := fields["action"].(string)
		if !isText {
			action = ""
		}
		switch action {
		case "create_conversation", "create_facts", "read_memories", "read_conversations", "read_tasks":
			actions = append(actions, action)
		default:
			r.refuse()
		}
	}
	return actions, null
}

func buildNotification(parent *reader) *Notification {
	fields, present := parent.object("proactive_notification")
	if !present {
		return nil
	}
	r := &reader{fields: fields}
	notification := &Notification{Scopes: r.set("scopes")}
	if r.bad {
		parent.refuse()
	}
	return notification
}

func buildChatTools(parent *reader) []ChatTool {
	list, null := parent.objects("chat_tools")
	if null {
		return nil
	}
	tools := make([]ChatTool, 0, len(list))
	for _, fields := range list {
		r := &reader{fields: fields}
		tool := ChatTool{
			Name: r.text("name"), Description: r.text("description"), Endpoint: r.text("endpoint"),
			Method: r.textOr("method", "POST"), AuthRequired: r.flag("auth_required", true),
			StatusMessage: r.optText("status_message"), IsMCP: r.flag("is_mcp", false),
			Transport: r.textOr("transport", "streamable_http"),
		}
		tool.Parameters = toolParameters(r)
		if r.bad {
			parent.refuse()
		}
		tools = append(tools, tool)
	}
	return tools
}

// toolParameters reads a tool's schema, stored as an object or as its JSON text. Text that
// is not JSON is dropped, not refused.
func toolParameters(r *reader) map[string]any {
	switch value := r.fields["parameters"].(type) {
	case nil:
		return nil
	case map[string]any:
		return value
	case string:
		var decoded any
		if err := json.Unmarshal([]byte(value), &decoded); err != nil {
			return nil
		}
		object, ok := decoded.(map[string]any)
		if !ok && decoded != nil {
			r.refuse()
		}
		return object
	default:
		r.refuse()
		return nil
	}
}
