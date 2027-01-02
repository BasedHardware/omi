package appstail

import "encoding/json"

// project keeps response models independent of internal storage fields.
func project(src, defaults data) data {
	for k := range defaults {
		if v, ok := src[k]; ok {
			defaults[k] = v
		}
	}
	return defaults
}

func persona(d data, adminView bool) data {
	fields := data{
		"id": nil, "name": nil, "uid": nil, "private": false, "approved": false, "status": "approved",
		"category": nil, "author": nil, "description": nil, "image": nil, "capabilities": []string{},
		"username": nil, "connected_accounts": []string{}, "external_integration": nil,
		"rating_avg": 0, "rating_count": 0, "enabled": false, "trigger_workflow_memories": true,
		"installs": 0, "score": nil, "proactive_notification": nil, "created_at": nil, "is_paid": false,
		"price": 0, "payment_plan": nil, "payment_link": nil, "is_user_paid": false, "thumbnails": []string{},
		"thumbnail_urls": []string{}, "is_influencer": false, "is_popular": false, "official": false,
		"chat_tools": []any{}, "source_code_url": nil, "disabled": false, "disabled_reason": nil,
		"disabled_at": nil, "disabled_error": nil, "email": nil, "memory_prompt": nil, "chat_prompt": nil,
		"persona_prompt": nil, "twitter": nil, "reviews": []any{}, "user_review": nil, "money_made": nil,
		"usage_count": nil, "payment_product_id": nil, "payment_price_id": nil, "payment_link_id": nil,
	}
	if adminView {
		fields["doc_id"] = nil
	}
	result := project(d, fields)
	if ext := obj(d["external_integration"]); ext != nil {
		result["external_integration"] = project(ext, data{
			"triggers_on": nil, "webhook_url": nil, "setup_completed_url": nil,
			"setup_instructions_file_path": nil, "is_instructions_url": true, "auth_steps": []any{},
			"app_home_url": nil, "actions": []any{}, "chat_tools_manifest_url": nil,
			"chat_messages_enabled": false, "chat_messages_target": "app", "chat_messages_notify": false, "mcp_server_url": nil,
			"mcp_sign_in_required": false,
		})
	}
	for i, t := range list(result["chat_tools"]) {
		list(result["chat_tools"])[i] = toolModel(obj(t))
	}
	return result
}

func toolModel(tool data) data {
	row := project(tool, data{"name": nil, "description": nil, "endpoint": nil, "method": "POST", "parameters": nil, "auth_required": true, "status_message": nil, "is_mcp": false, "transport": "streamable_http"})
	if schema, ok := row["parameters"].(string); ok {
		var params data
		if err := json.Unmarshal([]byte(schema), &params); err != nil {
			params = nil
		}
		row["parameters"] = params
	}
	return row
}

func pending(d data) data {
	for _, key := range []string{"id", "name", "uid", "private", "approved", "status", "category", "author", "description", "image"} {
		if _, ok := d[key]; !ok {
			d[key] = nil
		}
	}
	if _, ok := d["capabilities"]; !ok {
		d["capabilities"] = []string{}
	}
	return d
}
