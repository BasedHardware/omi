package rules

// AnnouncementForApp is what an app receives: declared fields only, never the stored record.
// The rest is for administrators, who read AnnouncementWire. models/announcement.py for_app is the same list.
func AnnouncementForApp(a Announcement) map[string]any {
	content := contentForApp(a.Content)
	if a.Targeting != nil {
		t := *a.Targeting
		a.Targeting = &Targeting{
			AppVersionMin: t.AppVersionMin, AppVersionMax: t.AppVersionMax,
			FirmwareVersionMin: t.FirmwareVersionMin, FirmwareVersionMax: t.FirmwareVersionMax,
			DeviceModels: t.DeviceModels, Platforms: t.Platforms, Trigger: t.Trigger,
		}
	}
	a.Content = content
	return AnnouncementWire(a)
}

func contentForApp(content map[string]any) map[string]any {
	out := plainValues(content, "title", "body", "image_url", "starts_on", "days")
	if cta, ok := content["cta"].(map[string]any); ok {
		out["cta"] = plainValues(cta, "text", "action")
	}
	if steps, ok := content["steps"].([]any); ok {
		out["steps"] = plainItems(steps, "title", "description", "image_url", "video_url", "highlight_text")
	}
	if changes, ok := content["changes"].([]any); ok {
		out["changes"] = plainItems(changes, "title", "description", "icon")
	}
	return out
}

func plainItems(items []any, keys ...string) []any {
	out := make([]any, 0, len(items))
	for _, item := range items {
		if fields, ok := item.(map[string]any); ok {
			out = append(out, plainValues(fields, keys...))
		}
	}
	return out
}

func plainValues(fields map[string]any, keys ...string) map[string]any {
	out := map[string]any{}
	for _, key := range keys {
		value, found := fields[key]
		switch value.(type) {
		case map[string]any, []any:
			continue
		}
		if found {
			out[key] = value
		}
	}
	return out
}
