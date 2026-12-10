package rules

import (
	"math"
	"strconv"
	"strings"
	"time"
)

// AnnouncementFromDoc is Announcement.from_dict applied to a stored document: it coerces a
// possibly hand-edited document to the model, or reports false when Python would skip the
// document as malformed. doc holds Firestore values (string, bool, int64, float64,
// time.Time, []any, map[string]any, nil); docID fills a missing id.
func AnnouncementFromDoc(doc map[string]any, docID string) (Announcement, bool) {
	out := Announcement{
		ID: pyString(doc["id"]), Type: AnnouncementGeneral, CreatedAt: time.Unix(0, 0).UTC(), Active: true,
		Content: map[string]any{},
	}
	if !truthy(doc["id"]) {
		out.ID = docID
	}
	if kind, ok := doc["type"].(string); ok && InAnnouncementTypes(kind) {
		out.Type = kind
	}
	if at, ok := coerceTime(doc["created_at"]); ok {
		out.CreatedAt = at
	}
	if at, ok := coerceTime(doc["expires_at"]); ok {
		out.ExpiresAt = &at
	}
	if active, ok := doc["active"].(bool); ok {
		out.Active = active
	}
	if content, ok := doc["content"].(map[string]any); ok {
		out.Content = content
	}
	out.DeviceModels = deviceModelsFromDoc(doc["device_models"])
	out.AppVersion, out.FirmwareVersion = optionalString(doc["app_version"]), optionalString(doc["firmware_version"])
	if raw, ok := doc["targeting"].(map[string]any); ok && len(raw) > 0 {
		if targeting, valid := TargetingFromDoc(raw); valid {
			out.Targeting = &targeting
		}
	}
	if raw, ok := doc["display"].(map[string]any); ok && len(raw) > 0 {
		if display, valid := DisplayFromDoc(raw); valid {
			out.Display = &display
		}
	}
	return out, true
}

// deviceModelsFromDoc keeps the non-null entries of a stored list as strings; a value that
// is not a list is no list.
func deviceModelsFromDoc(value any) []string {
	models, ok := value.([]any)
	if !ok {
		return nil
	}
	out := []string{}
	for _, model := range models {
		if model != nil {
			out = append(out, pyString(model))
		}
	}
	return out
}

// truthy is Python truthiness for a stored scalar.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case string:
		return v != ""
	case bool:
		return v
	case int64:
		return v != 0
	case float64:
		return v != 0
	default:
		return true
	}
}

// pyString is str(value) for a stored scalar.
func pyString(value any) string {
	switch v := value.(type) {
	case string:
		return v
	case int64:
		return strconv.FormatInt(v, 10)
	case float64:
		return PythonFloatRepr(v)
	case bool:
		if v {
			return "True"
		}
		return "False"
	default:
		return ""
	}
}

func optionalString(value any) *string {
	if value == nil {
		return nil
	}
	out := pyString(value)
	return &out
}

// coerceTime is _coerce_utc_datetime: a stored timestamp, or a non-blank ISO string (UTC
// when it carries no offset).
func coerceTime(value any) (time.Time, bool) {
	switch v := value.(type) {
	case time.Time:
		return v, true
	case string:
		if strings.TrimSpace(v) == "" {
			return time.Time{}, false
		}
		at, _, ok := ParseISO(strings.TrimSpace(v))
		return at, ok
	default:
		return time.Time{}, false
	}
}

// TargetingFromDoc validates a stored or submitted targeting object as the Targeting model
// does. Unknown keys are ignored; a wrong type refuses the whole object.
func TargetingFromDoc(raw map[string]any) (Targeting, bool) {
	out := Targeting{Trigger: TriggerVersionUpgrade}
	ok := true
	str := func(key string) *string {
		value, present := raw[key]
		if !present || value == nil {
			return nil
		}
		text, isText := value.(string)
		ok = ok && isText
		return &text
	}
	list := func(key string) []string {
		value, present := raw[key]
		if !present || value == nil {
			return nil
		}
		items, isList := value.([]any)
		ok = ok && isList
		out := make([]string, 0, len(items))
		for _, item := range items {
			text, isText := item.(string)
			ok = ok && isText
			out = append(out, text)
		}
		return out
	}
	out.AppVersionMin, out.AppVersionMax = str("app_version_min"), str("app_version_max")
	out.FirmwareVersionMin, out.FirmwareVersionMax = str("firmware_version_min"), str("firmware_version_max")
	out.DeviceModels, out.Platforms, out.TestUIDs = list("device_models"), list("platforms"), list("test_uids")
	if value, present := raw["trigger"]; present {
		trigger, isText := value.(string)
		ok = ok && isText && InTriggerTypes(trigger)
		out.Trigger = trigger
	}
	return out, ok
}

// DisplayFromDoc validates a stored or submitted display object as the Display model does.
func DisplayFromDoc(raw map[string]any) (Display, bool) {
	out := Display{Dismissible: true, ShowOnce: true}
	ok := true
	if value, present := raw["priority"]; present {
		priority, valid := modelInt(value)
		ok = ok && valid
		out.Priority = priority
	}
	instant := func(key string) *time.Time {
		value, present := raw[key]
		if !present || value == nil {
			return nil
		}
		at, valid := modelTime(value)
		ok = ok && valid
		return &at
	}
	flag := func(key string, fallback bool) bool {
		value, present := raw[key]
		if !present {
			return fallback
		}
		out, valid := modelBool(value)
		ok = ok && valid
		return out
	}
	out.StartAt, out.ExpiresAt = instant("start_at"), instant("expires_at")
	out.Dismissible, out.ShowOnce = flag("dismissible", true), flag("show_once", true)
	return out, ok
}

// modelInt is the model's lax integer: an integer, a bool (0 or 1), a float with no
// fraction, or a decimal string.
func modelInt(value any) (int64, bool) {
	switch v := value.(type) {
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	case int64:
		return v, true
	case float64:
		if v != math.Trunc(v) || math.Abs(v) > 9e15 {
			return 0, false
		}
		return int64(v), true
	case string:
		return PythonInt(v)
	default:
		return 0, false
	}
}

// modelBool is the model's lax boolean: a bool, 0 or 1, or one of the usual words.
func modelBool(value any) (bool, bool) {
	switch v := value.(type) {
	case bool:
		return v, true
	case int64:
		return v == 1, v == 0 || v == 1
	case float64:
		return v == 1, v == 0 || v == 1
	case string:
		switch strings.ToLower(v) {
		case "1", "true", "t", "yes", "y", "on":
			return true, true
		case "0", "false", "f", "no", "n", "off":
			return false, true
		}
	}
	return false, false
}

// modelTime is the model's datetime: a stored timestamp, an ISO string (UTC when naive) or
// a number of Unix seconds.
func modelTime(value any) (time.Time, bool) {
	switch v := value.(type) {
	case time.Time:
		return v, true
	case string:
		at, _, ok := ParseISO(strings.TrimSpace(v))
		return at, ok
	case int64:
		return time.Unix(v, 0).UTC(), true
	case float64:
		if math.IsNaN(v) || math.Abs(v) > 2e10 {
			return time.Time{}, false
		}
		whole, fraction := math.Modf(v)
		return time.Unix(int64(whole), int64(fraction*1e9)).UTC(), true
	default:
		return time.Time{}, false
	}
}
