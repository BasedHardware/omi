package mcpoauth

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func tools() map[string]string {
	return map[string]string{"get_memories": "memories.read", "search_memories": "memories.read", "create_memories": "memories.write",
		"get_deleted_conversations": "conversations.read", "get_conversations_by_ids": "conversations.read",
		"search_conversations": "conversations.read", "search_transcripts": "conversations.read",
		"create_memory": "memories.write", "edit_memory": "memories.write", "delete_memory": "memories.write", "get_conversations": "conversations.read", "get_conversation_by_id": "conversations.read"}
}
func (r *routes) data(p Ports) {
	for _, path := range []string{"/v1/mcp", "/v1/mcp/{$}", "/v1/mcp/sse"} {
		r.add("GET", path, public(), apix.SurfaceMCP, apix.DomainAuth, read, constant(output{Status: 405, Header: map[string]string{"Allow": "POST, HEAD, DELETE"}}))
		r.add("HEAD", path, mcp(), apix.SurfaceMCP, apix.DomainAuth, read, constant(output{Status: 200}))
		r.add("DELETE", path, mcp(), apix.SurfaceMCP, apix.DomainAuth, read, constant(output{Status: 204}))
		r.add("POST", path, mcp(), apix.SurfaceMCP, apix.DomainAuth, write, p.rpc(strings.TrimSuffix(path, "{$}")))
	}
	for _, spec := range []struct{ method, path, name string }{
		{"GET", "memories", "get_memories"}, {"POST", "memories", "create_memory"},
		{"PATCH", "memories/{memory_id}", "edit_memory"}, {"DELETE", "memories/{memory_id}", "delete_memory"},
		{"GET", "memories/search", "search_memories"},
		{"GET", "conversations/search", "search_conversations"}, {"GET", "conversations/deleted", "get_deleted_conversations"},
		{"GET", "conversations", "get_conversations"}, {"GET", "conversations/{conversation_id}", "get_conversation_by_id"},
	} {
		domain, e := apix.DomainMemories, read
		if strings.HasPrefix(spec.path, "conversations") {
			domain = apix.DomainConversations
		}
		if spec.method != "GET" {
			e = write
		}
		r.add(spec.method, "/v1/mcp/"+spec.path, mcp(), apix.SurfaceMCP, domain, e, p.rest(spec.name))
	}
	for _, resource := range []string{"memories", "conversations"} {
		domain := apix.DomainMemories
		maxRequests := 60
		if resource == "conversations" {
			domain = apix.DomainConversations
			maxRequests = 10
		}
		const prefix = "/v2/integrations/{app_id}/"
		auth := []apix.AuthClass{apix.AuthDevAPIKey}
		r.add("GET", prefix+resource, auth, apix.SurfaceDeveloperAPI, domain, read, p.integration(resource, false))
		r.add("POST", prefix+"user/"+resource, auth, apix.SurfaceDeveloperAPI, domain, write, p.integration(resource, true))
		(*r)[len(*r)-1].Policy.RateLimit = apix.RateLimit{Name: "integration:" + resource, Subject: apix.SubjectAppKey, Max: maxRequests, Window: time.Hour, Outage: apix.OutageRefuse}
	}
}
func (p Ports) integration(resource string, create bool) handler {
	return func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
		app, uid := in.Path("app_id"), last(in.Query("uid"))
		if uid == "" {
			return output{}, missing("query", "uid")
		}
		if c.Tenant() != uid || app == "" || c.Principal().RateKey != app+":"+uid {
			return output{}, problem(403, "Invalid integrationAPI key")
		}
		name := "read_" + resource
		args := params(in)
		if create {
			name = "create_" + resource
			d, e := body(in)
			if e != nil {
				return output{}, e
			}
			args = d
			if resource == "memories" && strings.TrimSpace(str(d, "text")) == "" && len(valueOrZero[[]any](d["memories"])) == 0 {
				return output{}, problem(422, "Either text or explicit memories(facts) are required and cannot be empty")
			}
			if resource == "conversations" {
				conversationDefaults(args, app)
			}
		}
		if !slices.Contains(c.Principal().Scopes, name) {
			return output{}, problem(403, "App does not have the capability to "+strings.ReplaceAll(name, "_", " "))
		}
		return p.integrationResult(ctx, c, Operation{Name: name, AppID: app, Arguments: args})
	}
}
func params(in apix.Input) object {
	o := object{}
	for _, k := range []string{"limit", "offset", "categories", "sort", "reviewed", "manually_added", "updated_after", "updated_since", "include_activity", "include_sensitive", "cursor", "start_date", "end_date", "include_discarded", "deleted_since", "timezone", "query", "max_transcript_segments", "include_transcript", "statuses", "language"} {
		if v := in.Query(k); len(v) > 0 {
			o[k] = last(v)
			if k == "statuses" {
				o[k] = v
			}
		}
	}
	return o
}
func (p Ports) execute(ctx context.Context, c apix.Call, op Operation) (output, error) {
	result, err := p.runProduct(ctx, c, op)
	if err != nil {
		return output{}, err
	}
	return output{Body: result.Body, Header: result.Headers}, nil
}
func (p Ports) rest(name string) handler {
	return func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
		scope := tools()[name]
		if c.Tenant() == "" || !slices.Contains(c.Principal().Scopes, scope) {
			return output{}, problem(403, "Insufficient scope: "+scope)
		}
		args, bad := restArgs(name, in)
		if bad != nil {
			return output{}, bad
		}
		out, err := p.execute(ctx, c, Operation{Name: name, Arguments: args})
		if err == nil && (name == "edit_memory" || name == "delete_memory") {
			out.Body = object{"status": "ok"}
		}
		return out, err
	}
}

func restArgs(name string, in apix.Input) (object, *apix.Error) {
	args := params(in)
	switch name {
	case "get_memories", "get_conversations", "get_deleted_conversations", "search_memories", "search_conversations":
		return listArgs(name, in, args)
	case "create_memory":
		d, e := body(in)
		if e != nil {
			return nil, e
		}
		if _, ok := d["content"].(string); !ok {
			return nil, missing("body", "content")
		}
		args = d
	case "edit_memory", "delete_memory":
		args["memory_id"] = in.Path("memory_id")
		if name == "edit_memory" {
			v := in.Query("value")
			if len(v) == 0 {
				return nil, missing("query", "value")
			}
			args["content"] = last(v)
		}
	case "get_conversation_by_id":
		id := in.Path("conversation_id")
		if id == "" || id == "." || id == ".." || len(id) > 1500 || strings.Contains(id, "/") || strings.HasPrefix(id, "__") && strings.HasSuffix(id, "__") {
			return nil, problem(400, "conversation_id is not a valid document id")
		}
		args["conversation_id"] = id
	}
	return args, nil
}

func (p Ports) integrationResult(ctx context.Context, c apix.Call, op Operation) (output, error) {
	if strings.HasPrefix(op.Name, "read_") {
		if bad := integrationBounds(op.Arguments); bad != nil {
			return output{}, bad
		}
	}
	o, err := p.execute(ctx, c, op)
	if err != nil {
		return output{}, err
	}
	if op.Name == "create_memories" {
		o.Body = object{}
	}
	return o, nil
}

func conversationDefaults(args object, app string) {
	args["source"] = "external_integration"
	args["app_id"] = app
	if str(args, "language") == "" {
		args["language"] = "en"
	}
}

func (p Ports) runProduct(ctx context.Context, c apix.Call, op Operation) (Result, error) {
	scope := tools()[op.Name]
	if op.AppID == "" && strings.HasPrefix(scope, "memories.") {
		principal := c.Principal()
		allowed, err := p.Store(ctx, c, c.Tenant()).MemoryAccess(principal.RateKey, principal.Class == apix.AuthMCPOAuth, scope == "memories.write")
		if err != nil {
			return Result{}, err
		}
		if !allowed {
			return Result{}, problem(403, "This credential is not permitted to "+strings.TrimPrefix(scope, "memories.")+" memories. Check that it has the "+scope+" permission, or reconnect the account.")
		}
	}
	return p.Product.Execute(ctx, c, op)
}
