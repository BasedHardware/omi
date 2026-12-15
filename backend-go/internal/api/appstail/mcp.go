package appstail

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"html"
	"maps"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ErrAuthentication means discovery needs a fresh bearer.
var ErrAuthentication = errors.New("MCP authentication required")

func (p Ports) add(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	if p.MCP == nil {
		return apix.Output{}, unavailable()
	}
	server := strings.TrimRight(strings.TrimSpace(str(r.fields, "mcp_server_url")), "/")
	name := strings.TrimSpace(str(r.fields, "name"))
	desc := str(r.fields, "description")
	if desc == "" {
		desc = "MCP server tools from " + name
	}
	if p.Identity == nil {
		return apix.Output{}, unavailable()
	}
	account, err := p.Identity.Account(ctx, c)
	if err != nil {
		return apix.Output{}, err
	}
	meta, err := p.MCP.Discover(ctx, c, server)
	if err != nil {
		return apix.Output{}, err
	}
	id := p.NewID()
	ext := data{"mcp_server_url": server}
	d := data{"id": id, "uid": c.Tenant(), "name": name, "description": strings.TrimSpace(desc), "image": meta.Logo,
		"author": str(account, "display_name"), "email": str(account, "email"), "category": "utilities-and-tools",
		"private": true, "approved": false, "capabilities": []string{"chat"}, "created_at": p.Clock.Now().UTC(),
		"status": "approved", "external_integration": ext, "chat_tools": []data{}}
	result := data{"app_id": id, "requires_oauth": meta.Authorization != "", "auth_url": nil, "tools_count": nil, "tool_names": []string{}}
	if meta.Authorization != "" {
		d["status"] = "pending_mcp_auth"
		result["auth_url"], err = p.register(ctx, c, id, meta, ext)
	} else {
		var tools []data
		tools, err = p.MCP.Tools(ctx, c, server, "")
		if errors.Is(err, ErrAuthentication) {
			return apix.Output{}, fail(422, "MCP server requires authentication")
		}
		if err != nil {
			return apix.Output{}, discoveryError(err, "Failed to discover MCP tools")
		}
		if len(tools) == 0 {
			return apix.Output{}, fail(422, "No tools found on the MCP server")
		}
		ext["mcp_server_url"] = resolved(server, tools)
		err = serialize(d, result, tools)
	}
	if err != nil {
		return apix.Output{}, err
	}
	return body(result), p.Store.Apply(ctx, c, Change{ID: id, Owner: c.Tenant(), Fields: d})
}

func discoveryError(err error, msg string) error {
	if problem, ok := errors.AsType[*apix.Error](err); ok {
		return problem
	}
	return fail(502, msg)
}

func resolved(server string, tools []data) string {
	if len(tools) > 0 && str(tools[0], "endpoint") != "" {
		return str(tools[0], "endpoint")
	}
	return server
}

func serialize(d, result data, tools []data) error {
	names := make([]string, 0, len(tools))
	stored := make([]data, 0, len(tools))
	for _, tool := range tools {
		names = append(names, str(tool, "name"))
		row := toolModel(tool)
		if obj(row["parameters"]) != nil {
			b, err := json.Marshal(row["parameters"])
			if err != nil {
				return err
			}
			row["parameters"] = string(b)
		}
		stored = append(stored, row)
	}
	d["chat_tools"] = stored
	result["tools_count"], result["tool_names"] = len(names), names
	return nil
}

func (p Ports) register(ctx context.Context, c apix.Call, id string, meta Provider, ext data) (string, error) {
	base := strings.TrimRight(p.BaseURL, "/")
	if base == "" {
		return "", fail(500, "BASE_API_URL not configured")
	}
	if meta.Registration == "" {
		return "", fail(422, "MCP server requires OAuth but does not support dynamic client registration")
	}
	redirect := base + "/v1/apps/mcp/callback"
	client, secret, err := p.MCP.Register(ctx, c, meta, redirect)
	if err != nil {
		return "", discoveryError(err, "OAuth client registration failed")
	}
	tokens := data{"client_id": client, "client_secret": secret, "redirect_uri": redirect, "token_endpoint": meta.Token}
	ext["mcp_oauth_tokens"] = tokens
	return p.authorization(ctx, c, id, meta, tokens)
}

func (p Ports) authorization(ctx context.Context, c apix.Call, id string, meta Provider, tokens data) (string, error) {
	state := rand.Text() + rand.Text()
	url, verifier, err := p.MCP.Authorize(ctx, c, meta, str(tokens, "client_id"), str(tokens, "redirect_uri"), state)
	if err != nil {
		return "", err
	}
	if verifier == "" || url == "" {
		return "", unavailable()
	}
	tokens["code_verifier"] = verifier
	if err = p.Store.State(ctx, c, state, id); err != nil {
		return "", fail(500, "Failed to initialize OAuth flow")
	}
	return url, nil
}

func (p Ports) reconnect(ctx context.Context, c apix.Call, r request, ch Change) (apix.Output, error) {
	ext := obj(ch.Before["external_integration"])
	server := str(ext, "mcp_server_url")
	tokens := maps.Clone(obj(ext["mcp_oauth_tokens"]))
	if r.op == "authorize" && (server == "" || str(tokens, "client_id") == "" || str(tokens, "redirect_uri") == "") {
		return apix.Output{}, fail(422, "App is not an OAuth MCP server app")
	}
	if server == "" {
		return apix.Output{}, fail(422, "App is not an MCP server app")
	}
	if p.MCP == nil {
		return apix.Output{}, unavailable()
	}
	ch.Catalog = false
	if r.op == "refresh" {
		return p.refresh(ctx, c, ch, server, tokens)
	}
	meta, err := p.MCP.Discover(ctx, c, server)
	if err != nil || meta.Authorization == "" {
		return apix.Output{}, fail(502, "MCP server authorization is unavailable")
	}
	url, err := p.authorization(ctx, c, r.id, meta, tokens)
	if err != nil {
		return apix.Output{}, err
	}
	ch.Fields = data{"external_integration.mcp_oauth_tokens.code_verifier": tokens["code_verifier"]}
	return body(data{"auth_url": url}), p.Store.Apply(ctx, c, ch)
}

func (p Ports) refresh(ctx context.Context, c apix.Call, ch Change, server string, tokens data) (apix.Output, error) {
	tools, err := p.MCP.Tools(ctx, c, server, str(tokens, "access_token"))
	ch.Fields = data{}
	if errors.Is(err, ErrAuthentication) {
		if str(tokens, "refresh_token") == "" {
			return apix.Output{}, fail(401, "MCP server requires re-authorization")
		}
		fresh, e := p.MCP.Refresh(ctx, c, tokens)
		if e != nil {
			return apix.Output{}, e
		}
		tokens["access_token"] = fresh["access_token"]
		if str(fresh, "refresh_token") != "" {
			tokens["refresh_token"] = fresh["refresh_token"]
		}
		tools, err = p.MCP.Tools(ctx, c, server, str(tokens, "access_token"))
		ch.Fields["external_integration.mcp_oauth_tokens"] = tokens
		ch.Fields["external_integration.mcp_sign_in_required"] = false
	}
	if err != nil {
		return apix.Output{}, discoveryError(err, "Failed to discover tools")
	}
	result := data{}
	if err = serialize(ch.Fields, result, tools); err != nil {
		return apix.Output{}, err
	}
	review(&ch, false)
	return body(result), p.Store.Apply(ctx, c, ch)
}

// Normalize stored JSON schemas before comparing the reviewed tool surface.
func toolKey(v any) string {
	raw, err := json.Marshal(v)
	if err != nil {
		return "invalid"
	}
	var tools []data
	if json.Unmarshal(raw, &tools) != nil {
		return "invalid"
	}
	if len(tools) == 0 {
		return "[]"
	}
	for i, tool := range tools {
		tools[i] = toolModel(tool)
	}
	normalized, err := json.Marshal(tools)
	if err != nil {
		return "invalid"
	}
	return string(normalized)
}

func review(ch *Change, callback bool) {
	d := ch.Before
	if d["private"] != true && (!callback || d["approved"] == true) && toolKey(d["chat_tools"]) != toolKey(ch.Fields["chat_tools"]) {
		ch.Catalog = true
		ch.Fields["approved"], ch.Fields["status"] = false, "under-review"
	} else if callback && d["status"] == "pending_mcp_auth" {
		ch.Fields["status"] = "approved"
		if d["private"] == false && d["approved"] != true {
			ch.Fields["status"] = "under-review"
		}
	}
}

func page(status int, title, detail string) apix.Output {
	return apix.Output{Status: status, Header: map[string]string{"Content-Type": "text/html; charset=utf-8"}, Raw: []byte("<html><body><h1>" + title + "</h1>" + detail + "</body></html>")}
}

func (p Ports) callback(ctx context.Context, c apix.Call, r request) (apix.Output, error) {
	id, uid, err := p.Store.Consume(ctx, c, r.state)
	if err != nil {
		return apix.Output{}, err
	}
	if id == "" || uid == "" {
		return page(400, "Invalid or expired state parameter", ""), nil
	}
	d, err := p.Store.App(ctx, c, id)
	if err != nil {
		return apix.Output{}, err
	}
	if d == nil {
		return page(404, "App not found", ""), nil
	}
	if d["uid"] != uid {
		return page(403, "OAuth state does not match app owner", ""), nil
	}
	ext := obj(d["external_integration"])
	tokens := maps.Clone(obj(ext["mcp_oauth_tokens"]))
	if str(tokens, "token_endpoint") == "" {
		return page(400, "OAuth configuration missing", ""), nil
	}
	if p.MCP == nil {
		return apix.Output{}, unavailable()
	}
	fresh, err := p.MCP.Exchange(ctx, c, tokens, r.code)
	if err != nil || str(fresh, "access_token") == "" {
		return failurePage("Token exchange failed", "<p>Failed to exchange authorization code for access token.</p>")
	}
	tokens["access_token"], tokens["refresh_token"] = fresh["access_token"], fresh["refresh_token"]
	if seconds := lifetime(fresh["expires_in"]); seconds > 0 {
		tokens["expires_at"] = float64(p.Clock.Now().UnixMilli())/1000 + seconds
	}
	server := str(ext, "mcp_server_url")
	tools, err := p.MCP.Tools(ctx, c, server, str(tokens, "access_token"))
	if err != nil {
		return failurePage("Tool discovery failed", "<p>Failed to discover tools on the MCP server.</p>")
	}
	ch := Change{ID: id, Owner: uid, Before: d, Catalog: true, Fields: data{"external_integration.mcp_server_url": resolved(server, tools), "external_integration.mcp_oauth_tokens": tokens, "external_integration.mcp_sign_in_required": false}}
	result := data{}
	if err = serialize(ch.Fields, result, tools); err != nil {
		return apix.Output{}, err
	}
	review(&ch, true)
	if err = p.Store.Apply(ctx, c, ch); errors.Is(err, ErrChanged) {
		return page(409, "Authorization superseded", "<p>Return to the app and finish the latest connection attempt.</p>"), nil
	}
	if err != nil {
		return apix.Output{}, err
	}
	names, ok := result["tool_names"].([]string)
	if !ok {
		return apix.Output{}, unavailable()
	}
	detail := fmt.Sprintf("<p>%d tools</p><p>%s</p><p>You can close this window and return to the app.</p>", len(names), html.EscapeString(strings.Join(names, ", ")))
	return page(200, "Connected!", detail), p.Store.Enable(ctx, c, uid, id)
}

func lifetime(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int:
		return float64(n)
	case int64:
		return float64(n)
	}
	return 0
}

// ErrChanged means another writer superseded a previously read document.
var ErrChanged = errors.New("app changed")

func failurePage(title, detail string) (apix.Output, error) { return page(502, title, detail), nil }
