package appscatalog_test

import (
	"net/http"
	"os"
	"regexp"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
)

// stored is a document every required field of which is present.
func stored(id string, change func(map[string]any)) map[string]any {
	fields := map[string]any{
		"id": id, "name": "App " + id, "category": "other", "author": "Author", "description": "About " + id,
		"image": "https://img.example.test/" + id + ".png", "capabilities": []any{"chat"},
		"approved": true, "private": false, "uid": "uid-test-owner",
	}
	if change != nil {
		change(fields)
	}
	return fields
}

func TestBuildAppFillsTheModelsDefaults(t *testing.T) {
	t.Parallel()
	app, ok := appscatalog.BuildApp(stored("a", func(f map[string]any) {
		delete(f, "approved")
		delete(f, "private")
		delete(f, "uid")
	}))
	if !ok {
		t.Fatal("a document with every required field is accepted")
	}
	if app.Approved || app.Private || app.Owner != nil || app.Status != "approved" || !app.TriggerWorkflowMemories {
		t.Fatalf("defaults: %+v", app)
	}
	if app.RatingAvg == nil || *app.RatingAvg != 0 || app.Price == nil || *app.Price != 0 || app.Score != nil {
		t.Fatalf("numeric defaults: rating %v price %v score %v", app.RatingAvg, app.Price, app.Score)
	}
	if app.IsPaid == nil || *app.IsPaid || app.ConnectedAccounts == nil || app.Thumbnails == nil || app.ChatTools == nil {
		t.Fatalf("optional defaults: %+v", app)
	}
}

func TestBuildAppKeepsAStoredNullOnAnOptionalField(t *testing.T) {
	t.Parallel()
	app, ok := appscatalog.BuildApp(stored("a", func(f map[string]any) {
		f["is_paid"], f["price"], f["rating_avg"], f["thumbnails"], f["chat_tools"] = nil, nil, nil, nil, nil
	}))
	if !ok || app.IsPaid != nil || app.Price != nil || app.RatingAvg != nil || app.Thumbnails != nil || app.ChatTools != nil {
		t.Fatalf("a null optional field stays null: %+v, %v", app, ok)
	}
}

func TestBuildAppSortsSetsAndReadsNestedModels(t *testing.T) {
	t.Parallel()
	app, ok := appscatalog.BuildApp(stored("a", func(f map[string]any) {
		f["capabilities"] = []any{"memories", "chat", "chat", "external_integration"}
		f["created_at"] = time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
		f["proactive_notification"] = map[string]any{"scopes": []any{"user_name", "user_chat"}}
		f["external_integration"] = map[string]any{
			"webhook_url": "https://hook.example.test/a", "auth_steps": []any{map[string]any{"name": "Sign in", "url": "https://a.example.test"}},
			"actions": []any{map[string]any{"action": "create_facts"}}, "mcp_server_url": "https://mcp.example.test",
		}
		f["chat_tools"] = []any{map[string]any{"name": "t", "description": "d", "endpoint": "https://a.example.test/t", "parameters": `{"type":"object"}`}}
	}))
	if !ok {
		t.Fatal("the document is accepted")
	}
	if !slices.Equal(app.Capabilities, []string{"chat", "external_integration", "memories"}) {
		t.Fatalf("capabilities = %v", app.Capabilities)
	}
	if !slices.Equal(app.Notification.Scopes, []string{"user_chat", "user_name"}) || app.CreatedAt.String() != "2026-12-01T10:00:00Z" {
		t.Fatalf("notification %v created %v", app.Notification, app.CreatedAt)
	}
	i := app.Integration
	if !app.HasMCP() || !i.IsInstructionsURL || i.ChatMessagesTarget != "app" || len(i.AuthSteps) != 1 || i.Actions[0] != "create_facts" {
		t.Fatalf("integration = %+v", i)
	}
	tool := app.ChatTools[0]
	if tool.Method != http.MethodPost || !tool.AuthRequired || tool.Transport != "streamable_http" || tool.Parameters["type"] != "object" {
		t.Fatalf("chat tool = %+v", tool)
	}
}

func TestBuildAppRefusesWhatTheModelRefuses(t *testing.T) {
	t.Parallel()
	for name, change := range map[string]func(map[string]any){
		"no id":                        func(f map[string]any) { delete(f, "id") },
		"no name":                      func(f map[string]any) { delete(f, "name") },
		"no capabilities":              func(f map[string]any) { delete(f, "capabilities") },
		"a numeric name":               func(f map[string]any) { f["name"] = int64(7) },
		"a null private flag":          func(f map[string]any) { f["private"] = nil },
		"capabilities that is no list": func(f map[string]any) { f["capabilities"] = "chat" },
		"a non-text capability":        func(f map[string]any) { f["capabilities"] = []any{int64(1)} },
		"an unknown action": func(f map[string]any) {
			f["external_integration"] = map[string]any{"actions": []any{map[string]any{"action": "delete_everything"}}}
		},
		"an auth step without a url": func(f map[string]any) {
			f["external_integration"] = map[string]any{"auth_steps": []any{map[string]any{"name": "x"}}}
		},
		"an unknown chat target":        func(f map[string]any) { f["external_integration"] = map[string]any{"chat_messages_target": "everyone"} },
		"a chat tool without a name":    func(f map[string]any) { f["chat_tools"] = []any{map[string]any{"description": "d", "endpoint": "e"}} },
		"a fractional install count":    func(f map[string]any) { f["installs"] = 1.5 },
		"an unparsable created_at":      func(f map[string]any) { f["created_at"] = "long ago" },
		"notification without scopes":   func(f map[string]any) { f["proactive_notification"] = map[string]any{} },
		"an integration that is a list": func(f map[string]any) { f["external_integration"] = []any{} },
	} {
		if _, ok := appscatalog.BuildApp(stored("a", change)); ok {
			t.Fatalf("%s: the document should be refused", name)
		}
	}
}

func TestBuildAppDropsToolParametersThatAreNotJSON(t *testing.T) {
	t.Parallel()
	app, ok := appscatalog.BuildApp(stored("a", func(f map[string]any) {
		f["chat_tools"] = []any{map[string]any{"name": "t", "description": "d", "endpoint": "e", "parameters": "{not json"}}
	}))
	if !ok || app.ChatTools[0].Parameters != nil {
		t.Fatalf("malformed parameters are dropped, the tool kept: %+v, %v", app.ChatTools, ok)
	}
}

func TestReduceRemovesCredentialsAtAnyDepthAndDetailFields(t *testing.T) {
	t.Parallel()
	fields := stored("a", func(f map[string]any) {
		f["client_secret"], f["chat_prompt"], f["email"] = "s3cret", "prompt", "owner@example.test"
		f["external_integration"] = map[string]any{
			"webhook_url": "https://hook.example.test", "mcp_oauth_tokens": map[string]any{"access_token": "tok"},
			"auth_steps": []any{map[string]any{"name": "n", "url": "u", "refresh_token": "r"}},
		}
	})
	reduced := appscatalog.Reduce(fields)
	integration, isObject := reduced["external_integration"].(map[string]any)
	steps, isList := integration["auth_steps"].([]any)
	if !isObject || !isList || len(steps) != 1 {
		t.Fatalf("the integration keeps its shape: %v", reduced)
	}
	step, isObject := steps[0].(map[string]any)
	if !isObject {
		t.Fatalf("the auth step keeps its shape: %v", steps)
	}
	for _, gone := range []any{reduced["client_secret"], reduced["chat_prompt"], reduced["email"], integration["mcp_oauth_tokens"], step["refresh_token"]} {
		if gone != nil {
			t.Fatalf("reduced form still carries %v", gone)
		}
	}
	if integration["webhook_url"] != "https://hook.example.test" || step["url"] != "u" || reduced["name"] != "App a" {
		t.Fatalf("reduced form lost a served field: %v", reduced)
	}
	if fields["client_secret"] != "s3cret" {
		t.Fatal("Reduce changed its input")
	}
	redacted := appscatalog.Redact(fields)
	if redacted["chat_prompt"] != "prompt" || redacted["client_secret"] != nil {
		t.Fatalf("Redact keeps detail fields and drops credentials: %v", redacted)
	}
}

// The heading is read from the Python model, so the two cannot drift apart.
func TestRedactLeavesOutAnUnusedPersonaPrompt(t *testing.T) {
	t.Parallel()
	src, err := os.ReadFile("../../../../backend/models/app.py")
	if err != nil {
		t.Fatal(err)
	}
	mark := regexp.MustCompile(`(?m)^GENERATED_PROMPT_MARK = '([^']+)'$`).FindSubmatch(src)
	if mark == nil {
		t.Fatal("backend/models/app.py no longer defines GENERATED_PROMPT_MARK as one quoted string")
	}
	generated := "You are Ada.\n" + string(mark[1]) + "\nfacts"
	for name, tc := range map[string]struct {
		capabilities any
		category     string
		prompt       any
		kept         bool
	}{
		"persona":                          {[]any{"chat", "persona"}, "personality-emulation", generated, true},
		"persona in another category":      {[]any{"persona"}, "other", generated, true},
		"persona category without the use": {[]any{"chat"}, "personality-emulation", generated, false},
		"other app":                        {[]any{"chat"}, "other", generated, false},
		"null capabilities":                {nil, "personality-emulation", generated, false},
		"missing capabilities":             {nil, "personality-emulation", generated, false},
		"empty capabilities":               {[]any{}, "personality-emulation", generated, false},
		"text":                             {"persona", "other", generated, false},
		"longer text":                      {"nonpersona", "other", generated, false},
		"map":                              {map[string]any{"persona": true}, "other", generated, false},
		"number":                           {int64(1), "other", generated, false},
		"boolean":                          {true, "other", generated, false},
		"nested list":                      {[]any{[]any{"persona"}}, "other", generated, false},
		"mixed list":                       {[]any{int64(1), []any{}, "persona"}, "other", generated, true},
		"typed prompt":                     {[]any{"chat"}, "other", "Typed by its owner.", true},
		"null prompt":                      {[]any{"chat"}, "other", nil, true},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			fields := stored("a", func(f map[string]any) {
				f["capabilities"], f["category"], f["persona_prompt"] = tc.capabilities, tc.category, tc.prompt
				if name == "missing capabilities" {
					delete(f, "capabilities")
				}
			})
			prompt, kept := appscatalog.Redact(fields)["persona_prompt"]
			if kept != tc.kept || (kept && prompt != tc.prompt) {
				t.Fatalf("persona_prompt = %v, kept %v, want kept %v", prompt, kept, tc.kept)
			}
			if fields["persona_prompt"] != tc.prompt {
				t.Fatal("Redact changed its input")
			}
		})
	}
}

func TestListFieldsAreTheListModelsFields(t *testing.T) {
	t.Parallel()
	fields := appscatalog.ListFields()
	seen := map[string]bool{}
	for _, field := range fields {
		if seen[field] {
			t.Fatalf("field %s is listed twice", field)
		}
		seen[field] = true
	}
	for _, detailOnly := range []string{"chat_prompt", "memory_prompt", "persona_prompt", "email", "twitter", "reviews"} {
		if seen[detailOnly] {
			t.Fatalf("%s is a detail field and must not be projected into a list", detailOnly)
		}
	}
	if len(fields) != 38 {
		t.Fatalf("AppBaseModel has 38 fields, ListFields has %d", len(fields))
	}
}
