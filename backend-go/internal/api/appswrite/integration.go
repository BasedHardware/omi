package appswrite

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (a action) integration(ctx context.Context, c apix.Call) error {
	ext := obj(a.body["external_integration"])
	if ext == nil {
		return nil
	}
	if err := normalize(ext, a.op == "create"); err != nil {
		return err
	}
	if url := str(ext, "chat_tools_manifest_url"); url != "" {
		result, err := a.Integrations.Manifest(ctx, c, url, false)
		if err != nil {
			return err
		}
		if len(result) > 0 {
			applyManifest(a.body, ext, result)
		}
	}
	return nil
}

func normalize(ext data, create bool) error {
	for key := range ext {
		switch key {
		case "triggers_on", "webhook_url", "setup_completed_url", "setup_instructions_file_path", "is_instructions_url", "auth_steps", "app_home_url", "actions", "chat_tools_manifest_url", "chat_messages_enabled", "chat_messages_target", "chat_messages_notify", "mcp_server_url":
		default:
			delete(ext, key)
		}
	}
	if create && len(ext) > 0 {
		if ext["triggers_on"] == nil && len(list(ext["actions"])) == 0 {
			return refuse(422, "Triggers on or actions is required")
		}
		if str(ext, "triggers_on") != "" {
			url := strings.TrimSpace(str(ext, "webhook_url"))
			if url == "" {
				return refuse(422, "external_integration.webhook_url is required")
			}
			ext["webhook_url"] = url
		}
	}
	return normalizeActions(ext)
}

func normalizeActions(ext data) error {
	allowed := []string{"create_conversation", "create_facts", "read_memories", "read_conversations", "read_tasks"}
	for _, v := range list(ext["actions"]) {
		action := str(obj(v), "action")
		if action == "" {
			return refuse(422, "Action field is required for each action")
		}
		if !slices.Contains(allowed, action) {
			return refuse(422, "Unsupported action type. Supported types: "+strings.Join(allowed, ", "))
		}
	}
	if path := strings.TrimSpace(str(ext, "setup_instructions_file_path")); path != "" {
		ext["setup_instructions_file_path"], ext["is_instructions_url"] = path, strings.HasPrefix(path, "http")
	}
	if steps := list(ext["auth_steps"]); len(steps) == 1 && str(ext, "app_home_url") == "" {
		url := str(obj(steps[0]), "url")
		if url == "" {
			return invalid("auth_steps")
		}
		ext["app_home_url"] = url
	}
	return nil
}

func applyManifest(d, ext, result data) int {
	tools := list(result["tools"])
	base := strings.TrimRight(str(ext, "app_home_url"), "/")
	for _, v := range tools {
		tool := obj(v)
		if path := str(tool, "endpoint"); strings.HasPrefix(path, "/") && !strings.HasPrefix(path, "//") {
			tool["endpoint"] = base + path
		}
	}
	if len(tools) > 0 {
		d["chat_tools"] = tools
	}
	messages := obj(result["chat_messages"])
	target := str(messages, "target")
	if target == "" {
		target = "app"
	}
	ext["chat_messages_enabled"], ext["chat_messages_notify"], ext["chat_messages_target"] = messages["enabled"] == true, messages["notify"] == true, target
	return len(tools)
}

func (a action) refresh(ctx context.Context, c apix.Call) (data, error) {
	ext := obj(a.app["external_integration"])
	if len(ext) == 0 {
		return nil, refuse(400, "App does not have external integration")
	}
	url := str(ext, "chat_tools_manifest_url")
	if url == "" {
		return nil, refuse(400, "App does not have a chat tools manifest URL")
	}
	result, err := a.Integrations.Manifest(ctx, c, url, true)
	if err != nil {
		return nil, err
	}
	if len(result) == 0 {
		return nil, refuse(502, "Failed to fetch manifest from external URL")
	}
	patch := data{"updated_at": a.now}
	next := data{"app_home_url": ext["app_home_url"]}
	n := applyManifest(patch, next, result)
	for _, k := range []string{"chat_messages_enabled", "chat_messages_notify", "chat_messages_target"} {
		patch["external_integration."+k] = next[k]
	}
	return data{"status": "ok", "tools_count": n}, a.Change(a.id, a.app, patch, a.app["approved"] == true && a.app["private"] != true, false)
}
