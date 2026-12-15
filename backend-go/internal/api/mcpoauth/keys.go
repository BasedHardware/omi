package mcpoauth

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func supported() []string {
	return []string{"memories.read", "memories.write", "conversations.read", "action_items.read", "action_items.write", "goals.read", "chat.read", "screen_activity.read", "people.read", "people.rename", "people.cleanup"}
}
func connector(name string) object {
	ids, required := []string{}, []string{}
	defaults := []string{"memories.read", "conversations.read", "action_items.read", "goals.read"}
	switch name {
	case "chatgpt":
		ids = []string{"omi-chatgpt-prod", "omi-chatgpt-dev"}
		required = defaults
	case "claude":
		ids = []string{"omi-claude-prod", "omi-claude-dev"}
		defaults = []string{}
	case "muse":
		ids = []string{"meta-muse"}
	}
	return object{"client_ids": ids, "required_scopes": required, "default_scopes": defaults}
}
func (p Ports) createKey(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	d, bad := body(in)
	if bad != nil {
		return output{}, bad
	}
	if _, ok := d["name"]; !ok {
		return output{}, missing("body", "name")
	}
	name := strings.TrimSpace(str(d, "name"))
	if name == "" {
		return output{}, problem(422, "Key name cannot be empty")
	}
	explicit := d["scopes"] != nil
	scopes := supported()[:10]
	if explicit {
		values := valueOrZero[[]any](d["scopes"])
		scopes = []string{}
		for _, v := range values {
			scope := valueOrZero[string](v)
			if !slices.Contains(supported(), scope) {
				return output{}, badScopes()
			}
			scopes = append(scopes, scope)
		}
		if len(scopes) == 0 {
			return output{}, badScopes()
		}
	}
	slices.Sort(scopes)
	key, err := p.Store(ctx, c, c.Tenant()).CreateKey(name, slices.Compact(scopes), explicit)
	if err != nil {
		return output{}, err
	}
	key["connector_access"] = connector("mcp_api_key")
	return output{Body: key}, nil
}
func badScopes() *apix.Error {
	return problem(400, "Invalid scopes. Available: ['"+strings.Join(supported(), "', '")+"']")
}
func (p Ports) deleteKey(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	if err := p.Store(ctx, c, c.Tenant()).DeleteKey(in.Path("key_id")); err != nil {
		return output{}, problem(503, "API key revocation temporarily unavailable")
	}
	return output{Status: 204}, nil
}
func (p Ports) grants(ctx context.Context, c apix.Call, _ apix.Input) (output, error) {
	grants, err := p.Store(ctx, c, c.Tenant()).Grants()
	access := object{}
	for _, k := range []string{"chatgpt", "mcp_api_key", "claude", "muse"} {
		access[k] = connector(k)
	}
	return output{Body: object{"grants": grants, "connector_access": access}}, err
}
func (p Ports) revoke(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
	found, err := p.Store(ctx, c, c.Tenant()).Revoke(in.Path("grant_id"))
	if err != nil {
		e := problem(503, "OAuth token store unavailable")
		e.Header = map[string]string{"Retry-After": "60"}
		return output{}, e
	}
	if !found {
		return output{}, problem(404, "OAuth grant not found")
	}
	return output{Status: 204}, nil
}

const version = "2026-07-28"

func (r *routes) discovery(p Ports) {
	r.wellKnown(p.Issuer, p.Resource)
	r.add("GET", "/.well-known/openai-apps-challenge", public(), apix.SurfaceWellKnown, apix.DomainAuth, read, constant(output{Raw: []byte("ZsVB_wpc4R35_tHloCZCokY6H2fBkKyBJrz-4MtXjYE"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}))
	base := strings.TrimRight(p.BaseURL, "/")
	if base == "" {
		base = p.Issuer
	}
	info := object{"endpoint": "/v1/mcp", "transport": "streamable-http", "protocol_version": version,
		"authentication": object{"methods": []string{"oauth2", "api_key"}, "api_key": object{"header": "Authorization", "format": "Bearer <api_key>"}, "oauth2": object{"authorization_endpoint": p.Issuer + "/authorize", "token_endpoint": p.Issuer + "/token", "resource": p.Resource, "scopes": supported()}},
		"instructions":   object{"step1": "Create an MCP API key in the Omi app (Settings > Developer > MCP)", "step2": "Set Server URL to: " + base + "/v1/mcp", "step3": "Set Authorization header to your key"}}
	r.add("GET", "/v1/mcp/sse/info", public(), apix.SurfaceMCP, apix.DomainAuth, read, constant(output{Body: info}))
}
