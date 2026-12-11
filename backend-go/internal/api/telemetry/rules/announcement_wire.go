package rules

import (
	"strconv"
	"time"
)

// ModelTime renders an instant as the response model does: ISO 8601 with "Z" for UTC or
// the numeric offset it was written with, and six fraction digits only when there are any.
func ModelTime(at time.Time) string {
	text := at.Format("2006-01-02T15:04:05")
	if micro := at.Nanosecond() / 1000; micro != 0 {
		text += "." + leftPad(strconv.Itoa(micro), 6)
	}
	_, offset := at.Zone()
	if offset == 0 {
		return text + "Z"
	}
	return text + at.Format("-07:00")
}

func optionalText(p *string) any {
	if p == nil {
		return nil
	}
	return *p
}

func optionalList(items []string) any {
	if items == nil {
		return nil
	}
	out := make([]any, len(items))
	for index, item := range items {
		out[index] = item
	}
	return out
}

// timeForm renders an optional instant either for a response (text) or for the store
// (a timestamp value).
type timeForm func(*time.Time) any

func wireTime(at *time.Time) any {
	if at == nil {
		return nil
	}
	return ModelTime(*at)
}

func storedTime(at *time.Time) any {
	if at == nil {
		return nil
	}
	return at.UTC()
}

func targetingFields(t Targeting) map[string]any {
	return map[string]any{
		"app_version_min": optionalText(t.AppVersionMin), "app_version_max": optionalText(t.AppVersionMax),
		"firmware_version_min": optionalText(t.FirmwareVersionMin),
		"firmware_version_max": optionalText(t.FirmwareVersionMax),
		"device_models":        optionalList(t.DeviceModels), "platforms": optionalList(t.Platforms),
		"trigger": t.Trigger, "test_uids": optionalList(t.TestUIDs),
	}
}

func displayFields(d Display, form timeForm) map[string]any {
	return map[string]any{
		"priority": d.Priority, "start_at": form(d.StartAt), "expires_at": form(d.ExpiresAt),
		"dismissible": d.Dismissible, "show_once": d.ShowOnce,
	}
}

func announcementFields(a Announcement, form timeForm) map[string]any {
	content := a.Content
	if content == nil {
		content = map[string]any{}
	}
	created := a.CreatedAt
	return map[string]any{
		"id": a.ID, "type": a.Type, "created_at": form(&created), "active": a.Active,
		"app_version": optionalText(a.AppVersion), "firmware_version": optionalText(a.FirmwareVersion),
		"device_models": optionalList(a.DeviceModels), "expires_at": form(a.ExpiresAt), "content": content,
	}
}

// AnnouncementWire is the JSON the Announcement response model serializes: every field,
// null for an absent one, instants as text.
func AnnouncementWire(a Announcement) map[string]any {
	out := announcementFields(a, wireTime)
	out["targeting"], out["display"] = nil, nil
	if a.Targeting != nil {
		out["targeting"] = targetingFields(*a.Targeting)
	}
	if a.Display != nil {
		out["display"] = displayFields(*a.Display, wireTime)
	}
	return out
}

// AnnouncementStored is Announcement.to_dict: the document written on create. Targeting
// and display are written only when set; instants are timestamps.
func AnnouncementStored(a Announcement) map[string]any {
	out := announcementFields(a, storedTime)
	if a.Targeting != nil {
		out["targeting"] = targetingFields(*a.Targeting)
	}
	if a.Display != nil {
		out["display"] = displayFields(*a.Display, storedTime)
	}
	return out
}

// AnnouncementUpdate is a field-valid update body. A nil pointer, slice or map is a field
// the caller did not send (or sent as null), which the route leaves alone.
type AnnouncementUpdate struct {
	Active          *bool
	AppVersion      *string
	FirmwareVersion *string
	DeviceModels    []string
	ExpiresAt       *time.Time
	Targeting       *Targeting
	Display         *Display
	Content         map[string]any
}

// Fields is the route's updates dict: the stored value of every field that was sent.
// Empty means there is nothing to update, which the route refuses.
func (u AnnouncementUpdate) Fields() map[string]any {
	out := map[string]any{}
	if u.Active != nil {
		out["active"] = *u.Active
	}
	if u.AppVersion != nil {
		out["app_version"] = *u.AppVersion
	}
	if u.FirmwareVersion != nil {
		out["firmware_version"] = *u.FirmwareVersion
	}
	if u.DeviceModels != nil {
		out["device_models"] = optionalList(u.DeviceModels)
	}
	if u.ExpiresAt != nil {
		out["expires_at"] = storedTime(u.ExpiresAt)
	}
	if u.Targeting != nil {
		out["targeting"] = targetingFields(*u.Targeting)
	}
	if u.Display != nil {
		out["display"] = displayFields(*u.Display, storedTime)
	}
	if u.Content != nil {
		out["content"] = u.Content
	}
	return out
}
