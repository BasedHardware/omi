package mcpoauth

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func versions() []string {
	return []string{version, "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"}
}
func serverInfo() object { return object{"name": "omi-mcp-server", "version": "1.0.0"} }
func failure(id any, code int, message string) object {
	return object{"jsonrpc": "2.0", "id": id, "error": object{"code": code, "message": message}}
}
func result(id any, d object, modern bool) object {
	if modern {
		d["resultType"] = "complete"
		d["_meta"] = object{"io.modelcontextprotocol/serverInfo": serverInfo()}
	}
	return object{"jsonrpc": "2.0", "id": id, "result": d}
}
func invalid(msg string) object { return failure(nil, -32600, "Invalid Request: "+msg+".") }
func envelope(m object) object {
	if m["jsonrpc"] != "2.0" {
		return invalid("jsonrpc must be '2.0'")
	}
	method := str(m, "method")
	if method == "" {
		return invalid("method must be a non-empty string")
	}
	id, has := m["id"]
	switch v := id.(type) {
	case nil, string:
	case json.Number:
		if _, err := v.Int64(); err != nil {
			return invalid("id must be a string or integer")
		}
	default:
		return invalid("id must be a string or integer")
	}
	if strings.HasPrefix(method, "notifications/") {
		if has {
			return invalid("notifications must not carry a request id")
		}
	} else if id == nil {
		return invalid("request methods require an id")
	}
	if raw, ok := m["params"]; ok {
		if _, ok := raw.(object); !ok {
			return failure(id, -32602, "Invalid params: params must be an object.")
		}
	}
	return nil
}
func messages(raw []byte) ([]object, bool, object) {
	var v any
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if !json.Valid(raw) || decoder.Decode(&v) != nil {
		return nil, false, nil
	}
	switch x := v.(type) {
	case object:
		return []object{x}, false, nil
	case []any:
		if len(x) == 0 {
			return nil, false, invalid("empty JSON-RPC batch")
		}
		if len(x) > 20 {
			return nil, false, invalid("batch exceeds 20 messages")
		}
		ms := make([]object, 0, len(x))
		for _, item := range x {
			m, ok := item.(object)
			if !ok {
				return nil, false, invalid("every batch element must be a JSON-RPC object")
			}
			ms = append(ms, m)
		}
		return ms, true, nil
	default:
		return nil, false, invalid("expected a JSON-RPC object")
	}
}
func meta(m object, k string) any {
	params := valueOrZero[object](m["params"])
	for _, src := range []object{params, m} {
		d := valueOrZero[object](src["_meta"])
		if v, ok := d["io.modelcontextprotocol/"+k]; ok {
			return v
		}
	}
	return nil
}
func protocol(in apix.Input, m object, batch bool) (string, object) {
	v, method, name := in.Header("Mcp-Protocol-Version"), in.Header("Mcp-Method"), in.Header("Mcp-Name")
	if m["method"] == "initialize" {
		v = ""
	}
	if v != "" && !slices.Contains(versions(), v) {
		o := failure(nil, -32022, "Unsupported MCP protocol version")
		valueOrZero[object](o["error"])["data"] = object{"supported": versions(), "requested": v}
		return "", o
	}
	if batch && (method != "" || name != "") {
		return "", failure(nil, -32020, "Mcp-Method and Mcp-Name headers cannot annotate a JSON-RPC batch request.")
	}
	if method != "" && method != m["method"] {
		return "", failure(m["id"], -32020, fmt.Sprintf("Mcp-Method header '%s' does not match message method '%s'.", method, m["method"]))
	}
	params := valueOrZero[object](m["params"])
	if name != "" && (m["method"] != "tools/call" || name != params["name"]) {
		return "", failure(m["id"], -32020, "Mcp-Name header does not match the tools/call params.name for this message.")
	}
	if declared, ok := meta(m, "protocolVersion").(string); ok && declared != "" {
		if v != "" && v != declared {
			return "", failure(nil, -32020, "MCP-Protocol-Version header '"+v+"' does not match the declared protocol version in the request body.")
		}
		v = declared
	}
	if v == version && m["id"] != nil && m["method"] != "initialize" {
		if _, ok := meta(m, "clientCapabilities").(object); !ok {
			return "", failure(m["id"], -32602, "Invalid params: _meta['io.modelcontextprotocol/clientCapabilities'] must be an object for protocol version "+version+".")
		}
	}
	return v, nil
}
func (p Ports) rpc(path string) handler {
	return func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
		if p.hosted != nil {
			bounded, cancel := context.WithTimeout(ctx, 24*time.Second)
			defer cancel()
			return p.handleRPC(bounded, c, in, path)
		}
		return p.handleRPC(ctx, c, in, path)
	}
}

func (p Ports) handleRPC(ctx context.Context, c apix.Call, in apix.Input, path string) (output, error) {
	ms, batch, bad := messages(in.Body)
	sse := strings.Contains(in.Header("Accept"), "text/event-stream")
	if bad != nil {
		return frames([]object{bad}, false, sse)
	}
	if len(ms) == 0 {
		return output{}, problem(400, "Invalid JSON body")
	}
	replies := []object{}
	for _, m := range ms {
		v, e := protocol(in, m, batch)
		if e != nil {
			return output{Status: 400, Body: e}, nil
		}
		if batch && v != "" && !slices.Contains(versions()[3:], v) {
			return frames([]object{failure(nil, -32600, "JSON-RPC batch requests are not supported for protocol version "+v+".")}, false, sse)
		}
	}
	if err := p.admitBatch(ctx, c, len(ms)); err != nil {
		return output{}, err
	}
	for _, m := range ms {
		v, _ := protocol(in, m, batch)
		if resp := p.dispatch(ctx, c, m, path, v == version); resp != nil {
			replies = append(replies, resp)
		}
	}
	return frames(replies, batch, sse)
}
func frames(rows []object, batch, sse bool) (output, error) {
	if len(rows) == 0 {
		return output{Status: 202}, nil
	}
	if !sse {
		if batch {
			return output{Body: rows}, nil
		}
		return output{Body: rows[0]}, nil
	}
	var b bytes.Buffer
	for _, row := range rows {
		data, err := json.Marshal(row)
		if err != nil {
			return output{}, err
		}
		b.WriteString("event: message\ndata: ")
		b.Write(data)
		b.WriteString("\n\n")
	}
	return output{Raw: b.Bytes(), Header: map[string]string{"Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"}}, nil
}
func (p Ports) dispatch(ctx context.Context, c apix.Call, m object, path string, modern bool) object {
	if err := envelope(m); err != nil {
		return err
	}
	id := m["id"]
	if id == nil {
		return nil
	}
	params := valueOrZero[object](m["params"])
	method := str(m, "method")
	switch method {
	case "initialize", "server/discover":
		d := object{"capabilities": object{"tools": object{}}, "serverInfo": serverInfo(), "instructions": p.registry.Instructions}
		if method == "initialize" {
			v := str(params, "protocolVersion")
			if !slices.Contains(versions()[1:], v) {
				v = "2025-11-25"
			}
			d["protocolVersion"] = v
		} else {
			d["supportedVersions"] = versions()
			d["ttlMs"] = 3600000
			d["cacheScope"] = "private"
		}
		return result(id, d, modern)
	case "ping":
		if !modern {
			return result(id, object{}, false)
		}
	case "tools/list":
		list := p.registry.list(c.Principal().Scopes)
		return result(id, object{"tools": list, "ttlMs": 3600000, "cacheScope": "private"}, modern)
	case "tools/call":
		return p.callTool(ctx, c, id, params, path, modern)
	}
	return failure(id, -32601, "Method not found: "+method)
}
func toolPayload(id any, d any, code, msg string, modern bool) object {
	if code != "" {
		d = object{"error": object{"code": code, "message": msg}}
	}
	data, err := json.Marshal(d)
	if err != nil {
		return failure(id, -32603, "Internal error")
	}
	out := object{"content": []object{{"type": "text", "text": string(data)}}, "structuredContent": d}
	if code != "" {
		out["isError"] = true
	}
	return result(id, out, modern)
}
func (p Ports) callTool(ctx context.Context, c apix.Call, id any, params object, path string, modern bool) object {
	name := str(params, "name")
	args, ok := params["arguments"].(object)
	if _, present := params["arguments"]; present && !ok {
		return toolPayload(id, nil, "invalid_arguments", "tools/call arguments must be an object.", modern)
	}
	if name == "" {
		return failure(id, -32602, "Tool name is required")
	}
	scope := p.registry.scope(name)
	if scope == "" || p.hosted != nil && !nativeRead(name) {
		return failure(id, -32601, "Unknown tool: "+name)
	}
	if !slices.Contains(c.Principal().Scopes, scope) {
		o := failure(id, -32003, "Insufficient scope: "+scope)
		uri := p.Issuer + "/.well-known/oauth-protected-resource" + strings.TrimSuffix(path, "/")
		valueOrZero[object](o["error"])["data"] = object{"_meta": object{"mcp/www_authenticate": fmt.Sprintf("Bearer resource_metadata=%q, error=\"insufficient_scope\", scope=%q", uri, scope)}}
		return o
	}
	if args == nil {
		args = object{}
	}
	r, err := p.runProduct(ctx, c, Operation{Name: name, Arguments: args, RPC: true})
	if err != nil {
		return productError(id, err, modern)
	}
	payload := toolPayload(id, r.Body, "", "", modern)
	if p.hosted != nil {
		raw, e := json.Marshal(payload)
		if e != nil || len(raw) > 120000 {
			return toolPayload(id, nil, "invalid_arguments", "The response exceeds the serialized response budget. Retry with a smaller limit or fewer fields.", modern)
		}
	}
	return payload
}

func productError(id any, err error, modern bool) object {
	if e, ok := errors.AsType[*apix.Error](err); ok {
		code := map[int]string{400: "invalid_arguments", 422: "invalid_arguments", 402: "paid_plan_required", 403: "authorization_denied", 404: "not_found", 429: "rate_limited", 503: "unavailable"}[e.Status]
		if msg, ok := e.Detail.(string); ok && code != "" {
			return toolPayload(id, nil, code, msg, modern)
		}
	}
	return toolPayload(id, nil, "internal", "Tool temporarily unavailable. Retry shortly.", modern)
}
